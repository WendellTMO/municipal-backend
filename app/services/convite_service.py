"""Convites de cadastro de aluno: o gestor pré-cadastra, o aluno conclui pelo link e PIN."""

import hashlib
import hmac
import logging
import os
import secrets
from datetime import UTC, date, datetime, timedelta
from typing import Any

from flask import current_app
from marshmallow.exceptions import ValidationError as MarshmallowValidationError
from sqlalchemy import func, update
from werkzeug.security import generate_password_hash

from app.core.authz import get_gestor_or_403
from app.core.exceptions import ConflictError, NotFoundError, RateLimitError, ValidationError
from app.core.transaction import transactional
from app.models.base import db
from app.models.convite import (
    ACEITO,
    CANCELADO,
    ENVIADO,
    EXPIRADO,
    PENDENTE,
    STATUS_DO_CONVITE,
    Convite,
)
from app.models.enum import UserRole, UserStatus
from app.models.geo import Instituicao
from app.models.rota import Rota, RotaAluno, RotaPonto
from app.models.user import Aluno, User
from app.schemas.validators import validate_phone
from app.services import aluno_service, recursos_service
from app.utils import audit_logger, validate_cpf, validate_email, validate_password, validate_uuid
from app.utils.email_sender import mail_configurado, send_email
from app.utils.email_template import montar_email_html

logger = logging.getLogger(__name__)

LIMITE_LOTE = 500
VALIDADE_DIAS = 7
PIN_MAX_TENTATIVAS = 5
MAX_TENTATIVAS_ENVIO = 3
# Até 10 por minuto: rajada de dezenas de e-mails numa conta Gmail nova parece abuso e pode
# cair no spam ou bloquear o envio por um tempo.
LIMITE_ENVIO_POR_EXECUCAO = 10

# Versão dos documentos publicados em /termos-de-uso e /politica-de-privacidade. O aceite grava
# esta versão no convite. Troque junto com o Anexo I (histórico) dos documentos.
TERMOS_DE_USO_VERSAO = "1.3"
TERMOS_DE_USO_TEXTO = (
    "Ao continuar, você declara que leu e concorda com os Termos de Serviço e com a Política de "
    "Privacidade do BusKá. Usamos seus dados (nome, e-mail, CPF, endereço e a localização durante "
    "as viagens) para organizar o transporte escolar do seu município. Esta é a versão de "
    "demonstração."
)

ENDERECO_CAMPOS = {
    "obrigatorios": ["logradouro", "numero", "bairro", "cidade", "estado"],
    "opcionais": ["cep", "complemento"],
}

CONVITE_INVALIDO = "Convite inválido ou expirado"
PIN_BLOQUEADO = "Muitas tentativas de PIN. Peça o reenvio do convite ao gestor."
CODIGO_INVALIDO = "E-mail ou código incorreto. Confira o e-mail do convite."


def _agora() -> datetime:
    return datetime.now(UTC)


# ─── Token e PIN: só o hash vai para o banco ───────────────────────────────────


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def hash_pin(convite_id: str, pin: str) -> str:
    """HMAC com o segredo da aplicação: um PIN de 6 dígitos não resiste a um hash simples.

    Amarrado ao convite (e não ao link) para o app aceitar o cadastro só com e-mail e PIN.
    """
    chave = current_app.config["JWT_SECRET_KEY"].encode()
    return hmac.new(chave, f"{convite_id}:{pin.strip()}".encode(), hashlib.sha256).hexdigest()


def gerar_token_e_pin(convite: Convite) -> tuple[str, str]:
    """Gera link e PIN novos, grava só os hashes e a validade. Chamado pelo job de envio."""
    token = secrets.token_urlsafe(32)
    pin = f"{secrets.randbelow(1_000_000):06d}"
    convite.token_hash = hash_token(token)
    convite.pin_hash = hash_pin(str(convite.id), pin)
    convite.pin_tentativas = 0
    convite.expira_em = _agora() + timedelta(days=VALIDADE_DIAS)
    return token, pin


def _voltar_para_fila(convite: Convite) -> None:
    convite.status = PENDENTE
    convite.token_hash = None
    convite.pin_hash = None
    convite.expira_em = None
    convite.pin_tentativas = 0
    convite.envio_tentativas = 0
    convite.enviado_em = None


def _expirar_vencidos(prefeitura_id) -> None:
    db.session.execute(
        update(Convite)
        .where(
            Convite.prefeitura_id == prefeitura_id,
            Convite.status == ENVIADO,
            Convite.expira_em <= _agora(),
        )
        .values(status=EXPIRADO)
    )
    db.session.commit()


# ─── Gestor: criar em lote ─────────────────────────────────────────────────────


def _texto(item: dict[str, Any], campo: str) -> str | None:
    valor = item.get(campo)
    if valor is None:
        return None
    if not isinstance(valor, str):
        raise ValidationError(f"O campo {campo} deve ser texto")
    valor = valor.strip()
    if valor == "":
        return None
    return valor


def _ids_validos(modelo, itens: list[dict[str, Any]], campo: str, prefeitura_id) -> set[str]:
    """Ids citados no lote que existem na prefeitura, numa query só por tipo."""
    candidatos = []
    for item in itens:
        valor = item.get(campo)
        if not isinstance(valor, str):
            continue
        try:
            candidatos.append(validate_uuid(valor.strip(), campo))
        except ValidationError:
            continue
    ids: set[str] = set()
    if not candidatos:
        return ids
    linhas = (
        db.session.query(modelo.id)
        .filter(modelo.prefeitura_id == prefeitura_id, modelo.id.in_(candidatos))
        .all()
    )
    for linha in linhas:
        ids.add(str(linha[0]))
    return ids


def _id_opcional(item: dict[str, Any], campo: str, rotulo: str, validos: set[str]) -> str | None:
    valor = _texto(item, campo)
    if valor is None:
        return None
    valor = valor.lower()
    if valor not in validos:
        raise ValidationError(f"{rotulo} inválido")
    return valor


def _lista_de_ids(item: dict[str, Any], campo: str) -> list[str]:
    valor = item.get(campo)
    if valor is None:
        return []
    if not isinstance(valor, list):
        raise ValidationError("Rota inválida")
    ids: list[str] = []
    for elemento in valor:
        if not isinstance(elemento, str):
            raise ValidationError("Rota inválida")
        ids.append(elemento.strip().lower())
    return ids


def _validar_item(item: dict[str, Any], validos: dict[str, set[str]]) -> dict[str, Any]:
    email = validate_email(_texto(item, "email") or "")

    nome = _texto(item, "nome")
    if nome is None:
        raise ValidationError("Nome é obrigatório")
    if len(nome) > 100:
        raise ValidationError("Nome deve ter no máximo 100 caracteres")

    telefone = _texto(item, "telefone")
    if telefone is not None:
        telefone = validate_phone(telefone)

    rota_id = _id_opcional(item, "rota_id", "Rota", validos["rota_id"])
    rotas_extras_ids: list[str] = []
    for extra in _lista_de_ids(item, "rotas_extras_ids"):
        if extra not in validos["rota_id"]:
            raise ValidationError("Rota inválida")
        if extra != rota_id and extra not in rotas_extras_ids:
            rotas_extras_ids.append(extra)

    return {
        "email": email,
        "nome": nome,
        "telefone": telefone,
        "instituicao_id": _id_opcional(
            item, "instituicao_id", "Instituição", validos["instituicao_id"]
        ),
        "rota_id": rota_id,
        "rotas_extras_ids": rotas_extras_ids,
    }


def _linha(posicao: int, email: str, resultado: str, motivo: str = "", convite_id=None) -> dict:
    return {
        "linha": posicao,
        "email": email,
        "resultado": resultado,
        "motivo": motivo,
        "id": str(convite_id) if convite_id else None,
    }


def _rotas_por_id(ids: list[str]) -> list[Rota]:
    if not ids:
        return []
    return Rota.query.filter(Rota.id.in_(ids)).all()


def criar_convites(gestor_id: str, itens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Grava convites PENDENTES em lote. Uma linha com problema não impede as outras."""
    gestor = get_gestor_or_403(gestor_id, "Apenas gestores podem convidar alunos")
    if len(itens) == 0:
        raise ValidationError("Envie ao menos um convite")
    if len(itens) > LIMITE_LOTE:
        raise ValidationError(f"O lote aceita no máximo {LIMITE_LOTE} convites")

    prefeitura_id = gestor.prefeitura_id
    gestor_uuid = gestor.id
    _expirar_vencidos(prefeitura_id)

    # Consultas em bloco: o custo em queries não cresce com o tamanho do lote.
    emails: list[str] = []
    for item in itens:
        if isinstance(item.get("email"), str):
            emails.append(item["email"].strip().lower())
    emails_com_conta: set[str] = set()
    for linha in db.session.query(User.email).filter(User.email.in_(emails)).all():
        emails_com_conta.add(linha[0])
    por_email: dict[str, Convite] = {}
    consulta = Convite.query.filter(
        Convite.prefeitura_id == prefeitura_id,
        Convite.email.in_(emails),
        Convite.status.in_([PENDENTE, ENVIADO, EXPIRADO]),
    )
    for existente in consulta.all():
        por_email[existente.email] = existente
    # As rotas extras entram na mesma conferência da rota principal, numa query só.
    citadas: list[dict[str, Any]] = []
    for item in itens:
        citadas.append(item)
        if isinstance(item.get("rotas_extras_ids"), list):
            for extra in item["rotas_extras_ids"]:
                citadas.append({"rota_id": extra})
    validos = {
        "instituicao_id": _ids_validos(Instituicao, itens, "instituicao_id", prefeitura_id),
        "rota_id": _ids_validos(Rota, citadas, "rota_id", prefeitura_id),
    }

    resultados: list[dict[str, Any]] = []
    gravados: dict[str, Convite] = {}
    with transactional():
        for posicao, item in enumerate(itens, start=1):
            email_informado = ""
            if isinstance(item.get("email"), str):
                email_informado = item["email"]
            try:
                dados = _validar_item(item, validos)
            except ValidationError as erro:
                resultados.append(_linha(posicao, email_informado, "INVALIDO", erro.message))
                continue
            except MarshmallowValidationError as erro:
                motivo = str(erro.messages[0])
                resultados.append(_linha(posicao, email_informado, "INVALIDO", motivo))
                continue

            email = dados["email"]
            if email in emails_com_conta:
                resultados.append(_linha(posicao, email, "PULADO", "E-mail já possui conta"))
                continue

            convite = por_email.get(email)
            if convite is not None and convite.status != EXPIRADO:
                resultados.append(
                    _linha(posicao, email, "PULADO", "Já existe convite em aberto", convite.id)
                )
                continue

            if convite is None:
                convite = Convite(prefeitura_id=prefeitura_id, email=email)
                resultado = "CRIADO"
            else:
                resultado = "RENOVADO"
            convite.criado_por_id = gestor_uuid
            convite.nome = dados["nome"]
            convite.telefone = dados["telefone"]
            convite.instituicao_id = dados["instituicao_id"]
            convite.rota_id = dados["rota_id"]
            convite.rotas_extras = _rotas_por_id(dados["rotas_extras_ids"])
            _voltar_para_fila(convite)
            db.session.add(convite)
            por_email[email] = convite
            gravados[email] = convite
            resultados.append(_linha(posicao, email, resultado))

        # O id do convite novo só existe depois do flush.
        db.session.flush()
        for linha in resultados:
            if linha["resultado"] in ("CRIADO", "RENOVADO"):
                linha["id"] = str(gravados[linha["email"]].id)

    audit_logger.log_user_action(
        action="criar_convites",
        user_id=gestor_id,
        resource_type="convite",
        details={"linhas": len(itens)},
    )
    return resultados


# ─── Gestor: listar, reenviar, cancelar ────────────────────────────────────────


def listar_convites(gestor_id: str, status: str | None = None) -> list[Convite]:
    gestor = get_gestor_or_403(gestor_id, "Apenas gestores podem listar convites")
    if status is not None and status not in STATUS_DO_CONVITE:
        raise ValidationError(f"Status inválido. Use: {', '.join(STATUS_DO_CONVITE)}")

    _expirar_vencidos(gestor.prefeitura_id)
    consulta = Convite.query.filter_by(prefeitura_id=gestor.prefeitura_id)
    if status is not None:
        consulta = consulta.filter_by(status=status)
    return consulta.order_by(Convite.created_at.desc()).all()


def _convite_da_prefeitura(gestor, convite_id: str) -> Convite:
    convite = db.session.get(Convite, validate_uuid(convite_id, "Convite"))
    if convite is None or convite.prefeitura_id != gestor.prefeitura_id:
        raise NotFoundError("Convite não encontrado")
    return convite


def reenviar_convite(gestor_id: str, convite_id: str) -> Convite:
    """Volta o convite para a fila. O job gera link e PIN novos, e os antigos deixam de valer."""
    gestor = get_gestor_or_403(gestor_id, "Apenas gestores podem reenviar convites")
    convite = _convite_da_prefeitura(gestor, convite_id)
    if convite.status in (ACEITO, CANCELADO):
        raise ConflictError("Este convite já foi aceito ou cancelado")

    with transactional():
        _voltar_para_fila(convite)

    audit_logger.log_user_action(
        action="reenviar_convite",
        user_id=gestor_id,
        resource_type="convite",
        resource_id=str(convite.id),
    )
    return convite


def cancelar_convite(gestor_id: str, convite_id: str) -> None:
    gestor = get_gestor_or_403(gestor_id, "Apenas gestores podem cancelar convites")
    convite = _convite_da_prefeitura(gestor, convite_id)
    if convite.status in (ACEITO, CANCELADO):
        raise ConflictError("Este convite já foi aceito ou cancelado")

    with transactional():
        convite.status = CANCELADO

    audit_logger.log_user_action(
        action="cancelar_convite",
        user_id=gestor_id,
        resource_type="convite",
        resource_id=str(convite.id),
    )


# ─── Aluno convidado: PIN e aceite ─────────────────────────────────────────────


def _convite_por_token(token: str) -> Convite:
    """Mesmo 404 para token inexistente, expirado, aceito ou cancelado."""
    convite = Convite.query.filter_by(token_hash=hash_token(token), status=ENVIADO).first()
    if convite is None or convite.expira_em is None or convite.expira_em <= _agora():
        raise NotFoundError(CONVITE_INVALIDO)
    return convite


def _conferir_pin(convite: Convite, pin: str, generico: bool = False) -> None:
    """Confere o PIN e conta os erros. `generico`: pelo app (e-mail e PIN) o erro não diz se o
    e-mail tem convite, para ninguém descobrir quem foi convidado."""
    if convite.pin_tentativas >= PIN_MAX_TENTATIVAS:
        raise RateLimitError(PIN_BLOQUEADO)
    if hmac.compare_digest(convite.pin_hash or "", hash_pin(str(convite.id), pin)):
        return

    # UPDATE atômico: requisições simultâneas não escapam da contagem.
    tentativas = db.session.execute(
        update(Convite)
        .where(Convite.id == convite.id)
        .values(pin_tentativas=Convite.pin_tentativas + 1)
        .returning(Convite.pin_tentativas)
    ).scalar_one()
    db.session.commit()
    restantes = PIN_MAX_TENTATIVAS - tentativas
    if restantes <= 0:
        raise RateLimitError(PIN_BLOQUEADO)
    if generico:
        raise ValidationError(CODIGO_INVALIDO)
    raise ValidationError(
        f"PIN incorreto. Restam {restantes} tentativa(s).",
        details={"tentativas_restantes": restantes},
    )


def _convite_por_email(email: str) -> Convite:
    """Convite enviado e ainda válido deste e-mail. Sem ele, o mesmo erro de PIN errado."""
    convite = (
        Convite.query.filter(
            func.lower(Convite.email) == (email or "").strip().lower(),
            Convite.status == ENVIADO,
            Convite.expira_em > _agora(),
        )
        .order_by(Convite.enviado_em.desc())
        .first()
    )
    if convite is None:
        raise ValidationError(CODIGO_INVALIDO)
    return convite


def _marcar_pin_validado(convite: Convite) -> None:
    """Funil: quem abriu o convite e acertou o PIN, mesmo sem terminar o cadastro."""
    if convite.pin_validado_em is None:
        convite.pin_validado_em = _agora()
        db.session.commit()


def validar_pin(token: str, pin: str) -> dict[str, Any]:
    """Só depois do PIN correto devolve os dados do convite e os termos de uso."""
    convite = _convite_por_token(token)
    _conferir_pin(convite, pin)
    _marcar_pin_validado(convite)
    return _dados_do_convite(convite)


def validar_codigo(email: str, pin: str) -> dict[str, Any]:
    """Pelo app: e-mail e PIN do convite no lugar do link."""
    convite = _convite_por_email(email)
    _conferir_pin(convite, pin, generico=True)
    _marcar_pin_validado(convite)
    return _dados_do_convite(convite)


def _dados_do_convite(convite: Convite) -> dict[str, Any]:
    return {
        "nome": convite.nome,
        "email": convite.email,
        "telefone": convite.telefone,
        "instituicao_id": str(convite.instituicao_id) if convite.instituicao_id else None,
        "instituicao_nome": convite.instituicao.nome if convite.instituicao else None,
        "rota_id": str(convite.rota_id) if convite.rota_id else None,
        "rota_nome": " e ".join(rota.nome for rota in convite.rotas) or None,
        "endereco_campos": ENDERECO_CAMPOS,
        "termos_versao": TERMOS_DE_USO_VERSAO,
        "termos_texto": TERMOS_DE_USO_TEXTO,
        "pede_responsavel": not responsavel_dispensado(convite.prefeitura_id),
        "instituicoes_opcoes": _opcoes_de_instituicao(convite),
    }


def _instituicoes_com_parada(convite: Convite) -> list[Instituicao]:
    """Instituições que o aluno pode escolher no cadastro: as que têm parada na rota do convite
    (sem rota, as da prefeitura que têm parada). As do catálogo sem ponto não servem: com elas o
    aluno não consegue confirmar presença."""
    consulta = Instituicao.query.filter(
        Instituicao.prefeitura_id == convite.prefeitura_id, Instituicao.ponto_id.isnot(None)
    )
    if convite.rotas:
        pontos_da_rota = db.session.query(RotaPonto.ponto_id).filter(
            RotaPonto.rota_id.in_([rota.id for rota in convite.rotas])
        )
        consulta = consulta.filter(Instituicao.ponto_id.in_(pontos_da_rota))
    return consulta.order_by(Instituicao.nome).all()


def _opcoes_de_instituicao(convite: Convite) -> list[dict[str, str]]:
    opcoes = []
    for instituicao in _instituicoes_com_parada(convite):
        opcoes.append({"id": str(instituicao.id), "nome": instituicao.nome})
    return opcoes


def _instituicoes_escolhidas(convite: Convite, dados: dict[str, Any]) -> list[Instituicao] | None:
    """As que o aluno marcou no cadastro, na ordem (a primeira é a principal). None se ele não
    mandou nenhuma (app antigo): vale a instituição do convite, como antes."""
    ids = dados.get("instituicao_ids")
    if not ids:
        return None
    validas: dict[str, Instituicao] = {}
    for valida in _instituicoes_com_parada(convite):
        validas[str(valida.id)] = valida
    escolhidas: list[Instituicao] = []
    for instituicao_id in ids:
        escolhida = validas.get(str(instituicao_id))
        if escolhida is None:
            raise ValidationError(
                "Escolha instituições da sua rota.", details={"field": "instituicao_ids"}
            )
        if escolhida not in escolhidas:
            escolhidas.append(escolhida)
    return escolhidas


def responsavel_dispensado(prefeitura_id: Any) -> bool:
    """Só na prefeitura da demo: o menor entra como o maior, sem consentimento do responsável.

    shortcut: a Política de Privacidade publicada ainda descreve o consentimento; desligar
    a chave dispensar_responsavel (tabela recurso) quando a demo acabar.
    """
    return recursos_service.ligado(recursos_service.DISPENSAR_RESPONSAVEL, prefeitura_id)


def exige_responsavel(aluno: Aluno) -> bool:
    return aluno.is_minor and not responsavel_dispensado(aluno.prefeitura_id)


def aceitar_convite(token: str, dados: dict[str, Any]) -> Aluno:
    """Cria o Aluno a partir do convite (link do e-mail)."""
    convite = _convite_por_token(token)
    _conferir_pin(convite, dados["pin"])
    return _criar_aluno_do_convite(convite, dados)


def aceitar_codigo(email: str, dados: dict[str, Any]) -> Aluno:
    """Cria o Aluno a partir do convite (pelo app, com e-mail e PIN)."""
    convite = _convite_por_email(email)
    _conferir_pin(convite, dados["pin"], generico=True)
    return _criar_aluno_do_convite(convite, dados)


def _criar_aluno_do_convite(convite: Convite, dados: dict[str, Any]) -> Aluno:
    """Maior de idade entra ACTIVE, menor aguarda o responsável (salvo DISPENSAR_RESPONSAVEL)."""
    if dados.get("aceite_termos") is not True:
        raise ValidationError("É preciso aceitar os termos de uso")
    senha = validate_password(dados["senha"])
    cpf = validate_cpf(dados["cpf"])
    nascimento: date = dados["data_nascimento"]
    if nascimento > date.today():
        raise ValidationError("Data de nascimento inválida")
    telefone = dados.get("telefone") or convite.telefone
    if telefone:
        telefone = validate_phone(telefone)

    if User.query.filter_by(email=convite.email).first():
        raise ConflictError("Este e-mail já está cadastrado.", field="email")
    if User.query.filter_by(cpf=cpf).first():
        raise ConflictError("Este CPF já está cadastrado.", field="cpf")
    escolhidas = _instituicoes_escolhidas(convite, dados)

    agora = _agora()
    with transactional():
        aluno = Aluno(
            prefeitura_id=convite.prefeitura_id,
            nome=convite.nome,
            email=convite.email,
            senha_hash=generate_password_hash(senha),
            cpf=cpf,
            telefone=telefone,
            role=UserRole.ALUNO,
            data_nascimento=nascimento,
            instituicao_id=convite.instituicao_id,
        )
        if exige_responsavel(aluno):
            if not dados.get("nome_responsavel"):
                raise ValidationError(
                    "Nome do responsável é obrigatório para menores de 18 anos",
                    details={"field": "nome_responsavel"},
                )
            aluno.status = UserStatus.PENDING_SIGNUP
            aluno.nome_responsavel = dados["nome_responsavel"]
            aluno.cpf_responsavel = dados.get("cpf_responsavel")
            aluno_service.preparar_consentimento_responsavel(aluno, dados.get("email_responsavel"))
        else:
            aluno.status = UserStatus.ACTIVE
            aluno.signup_completed_at = agora
        db.session.add(aluno)
        db.session.flush()
        if escolhidas:
            # A primeira marcada é a principal; as outras ficam como extras.
            aluno.instituicao_id = escolhidas[0].id
            # mypy vê a relationship como RelationshipProperty (igual em aluno_service).
            aluno.instituicoes_extras = escolhidas[1:]  # type: ignore[assignment]

        for rota in convite.rotas:
            db.session.add(RotaAluno(rota_id=rota.id, aluno_id=aluno.id))
        aluno_service.gravar_endereco_de_moradia(aluno, dados["endereco"])

        convite.status = ACEITO
        convite.aceito_em = agora
        # Funil: onde o cadastro foi concluído ("site" ou "app").
        convite.aceito_canal = dados.get("canal")
        if convite.pin_validado_em is None:
            convite.pin_validado_em = agora
        convite.termos_versao = TERMOS_DE_USO_VERSAO
        convite.aluno_id = aluno.id
        convite.pin_hash = None

    if exige_responsavel(aluno):
        aluno_service.enviar_email_consentimento_responsavel(aluno)

    audit_logger.log_user_action(
        action="aceitar_convite",
        user_id=str(aluno.id),
        resource_type="convite",
        resource_id=str(convite.id),
    )
    return aluno


# ─── Envio do e-mail (chamado pelo job_convites) ───────────────────────────────


def _montar_email(convite: Convite, link: str, pin: str, frontend_url: str) -> tuple[str, str, str]:
    """Assunto, texto simples e HTML do convite."""
    assunto = "Seu convite para o BusKá"
    url_web = frontend_url.rstrip("/")
    url_apk = f"{url_web}/buska.apk"
    texto = (
        f"Oi, {convite.nome}!\n\n"
        "Que bom ter você com a gente! Você foi convidado(a) para usar o BusKá, "
        "o app que ajuda a acompanhar o seu transporte escolar.\n"
        "Esta é uma versão de testes e a sua opinião vai ajudar muito a melhorar o app. "
        "Siga os passos abaixo, são rapidinhos.\n\n"
        "1. Conclua seu cadastro\n"
        "Abra o link e informe o código de acesso (PIN). O código é pessoal.\n"
        f"Link: {link}\n"
        f"Código de acesso (PIN): {pin}\n"
        "Já instalou o app? Toque em Recebi um convite e digite o seu e-mail e este código.\n"
        f"O convite vale por {VALIDADE_DIAS} dias. "
        "Se você não esperava este e-mail, ignore esta mensagem.\n\n"
        "2. Instale o BusKá\n"
        "ANDROID (pelo app):\n"
        "Ainda não temos o registro oficial do app na Play Store. "
        "Por isso você instala o app por um arquivo, em poucos toques.\n"
        f"- Baixe o arquivo: {url_apk}\n"
        "- Abra o arquivo baixado. Se o Android avisar sobre fontes desconhecidas, "
        "toque em Configurações e permita a instalação.\n"
        "- Toque em Instalar e depois em Abrir.\n"
        "IPHONE (pelo navegador):\n"
        "Ainda não temos a conta da Apple necessária para publicar o app na App Store. "
        "Por isso, no iPhone, você usa o BusKá pelo navegador (Safari), sem instalar nada.\n"
        f"- Abra no navegador (Safari): {url_web}\n"
        "- Para ter um ícone na tela inicial, toque em Compartilhar e depois em "
        "Adicionar à Tela de Início.\n\n"
        "3. Abra o app e entre\n"
        "Entre com o e-mail e a senha que você criou no cadastro. "
        "Se o app pedir permissão para enviar notificações, aceite: "
        "é assim que você recebe os avisos do ônibus.\n\n"
        "Qualquer dúvida ou problema, escreva para contato.buska@gmail.com. "
        "Dentro do app, o botão Enviar feedback leva a sua opinião direto para a equipe.\n\n"
        "Bem-vindo(a) a bordo! Equipe BusKá"
    )
    pagina = montar_email_html(
        titulo="Bem-vindo(a) ao BusKá!",
        preheader="Conclua seu cadastro no BusKá com o link e o código de acesso.",
        saudacao=f"Oi, {convite.nome}! 👋",
        paragrafos=[
            "Que bom ter você com a gente! Você foi convidado(a) para usar o BusKá, "
            "o app que ajuda a acompanhar o seu transporte escolar.",
            "Esta é uma versão de testes e a sua opinião vai ajudar muito a melhorar o app. "
            "Siga os passos abaixo, são rapidinhos.",
        ],
        botao_texto="Concluir meu cadastro",
        botao_url=link,
        pin=pin,
        validade=(
            f"O convite vale por {VALIDADE_DIAS} dias. "
            "Se você não esperava este e-mail, ignore esta mensagem."
        ),
        links_app=(url_apk, url_web),
    )
    return assunto, texto, pagina


def _desfazer_credenciais(convite: Convite) -> None:
    convite.token_hash = None
    convite.pin_hash = None
    convite.expira_em = None


def processar_envios() -> int:
    """Envia os convites PENDENTES: link e PIN novos a cada envio, só os hashes ficam salvos.

    Devolve quantos convites saíram da fila. Sem configuração de e-mail em produção,
    a fila fica intacta e nada de link ou PIN vai para o log.
    """
    frontend_url = (current_app.config.get("FRONTEND_URL") or "").strip()
    if frontend_url == "":
        logger.error("FRONTEND_URL vazio: convites continuam na fila.")
        return 0

    em_desenvolvimento = os.getenv("FLASK_ENV", "development") == "development"
    if not mail_configurado() and not em_desenvolvimento:
        logger.warning("E-mail não configurado: convites continuam na fila.")
        return 0

    pendentes = (
        Convite.query.filter(
            Convite.status == PENDENTE, Convite.envio_tentativas < MAX_TENTATIVAS_ENVIO
        )
        .order_by(Convite.created_at.asc())
        .limit(LIMITE_ENVIO_POR_EXECUCAO)
        .all()
    )

    enviados = 0
    for convite in pendentes:
        token, pin = gerar_token_e_pin(convite)
        link = f"{frontend_url.rstrip('/')}/convite/{token}"

        if mail_configurado():
            assunto, texto, pagina = _montar_email(convite, link, pin, frontend_url)
            try:
                send_email(
                    to=convite.email,
                    subject=assunto,
                    body_plain=texto,
                    body_html=pagina,
                    logo_inline=True,
                )
            except Exception:
                convite.envio_tentativas += 1
                _desfazer_credenciais(convite)
                db.session.commit()
                logger.exception("Falha ao enviar o convite %s", convite.id)
                continue
        else:
            logger.warning(
                "Desenvolvimento sem e-mail: convite de %s, link %s PIN %s",
                convite.email,
                link,
                pin,
            )

        convite.status = ENVIADO
        convite.enviado_em = _agora()
        db.session.commit()
        enviados += 1

    return enviados
