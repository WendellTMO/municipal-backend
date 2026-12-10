"""Layout HTML dos e-mails transacionais do BusKá (tabelas e CSS inline, sem JS)."""

from html import escape

COR_AZUL = "#0347D0"
FONTE = "Inter, -apple-system, 'Segoe UI', Roboto, Arial, sans-serif"
LOGO_CID = "logo-buska"
# Cores medidas nos pixels da logo antiga (buska-login-hero.png): "Bus" em degradê de
# amarelo (#FCC202) a laranja (#EE8502), média #F4A402; "Ká" em azul marinho #033871.
# Sobre o cabeçalho azul o marinho some, então lá "Ká" fica branco e "Bus" usa o amarelo claro.
AMARELO_CLARO = "#FCC202"
AMARELO = "#F4A402"
MARINHO = "#033871"


def _bloco_pin(pin: str) -> str:
    return (
        '<table role="presentation" align="center" cellpadding="0" cellspacing="0" border="0" '
        'style="margin:8px auto 20px auto;"><tr>'
        f'<td align="center" style="border:2px solid {COR_AZUL};border-radius:12px;'
        'background-color:#F2F5FA;padding:14px 28px;">'
        '<div style="font-size:12px;color:#5B6B85;text-transform:uppercase;'
        'letter-spacing:1px;padding-bottom:6px;">Seu código de acesso (PIN)</div>'
        f'<div style="font-size:34px;font-weight:700;color:{COR_AZUL};'
        f'letter-spacing:10px;padding-left:10px;font-family:{FONTE};">{escape(pin)}</div>'
        "</td></tr></table>"
        '<p style="margin:0 0 20px 0;font-size:13px;line-height:19px;color:#5B6B85;'
        'text-align:center;">Este código é pessoal. Ninguém do BusKá pede o seu PIN.</p>'
    )


def _botao(texto: str, url: str) -> str:
    return (
        '<table role="presentation" align="center" cellpadding="0" cellspacing="0" border="0" '
        'style="margin:8px auto 20px auto;"><tr>'
        f'<td align="center" bgcolor="{COR_AZUL}" style="border-radius:10px;">'
        f'<a href="{escape(url)}" target="_blank" '
        'style="display:inline-block;padding:16px 36px;font-size:17px;font-weight:700;'
        f'color:#FFFFFF;text-decoration:none;border-radius:10px;font-family:{FONTE};">'
        f"{escape(texto)}</a></td></tr></table>"
    )


def passo_numerado(numero: int, titulo: str, corpo_html: str) -> str:
    """Passo com número num círculo azul à esquerda. No Outlook o círculo vira quadrado."""
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        'style="margin:0 0 8px 0;border-top:1px solid #E3E8F0;table-layout:fixed;"><tr>'
        '<td width="44" valign="top" style="padding:20px 12px 0 0;">'
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>'
        f'<td width="30" height="30" align="center" valign="middle" bgcolor="{COR_AZUL}" '
        'style="width:30px;height:30px;border-radius:15px;font-size:16px;line-height:30px;'
        f'font-weight:700;color:#FFFFFF;font-family:{FONTE};">{numero}</td>'
        "</tr></table></td>"
        '<td valign="top" style="padding:20px 0 0 0;">'
        '<p style="margin:0 0 10px 0;font-size:18px;line-height:30px;font-weight:700;'
        f'color:#0F1B33;">{escape(titulo)}</p>{corpo_html}</td></tr></table>'
    )


def _cartao_plataforma(
    etiqueta: str, cor: str, titulo: str, explicacao: str, corpo_html: str
) -> str:
    """Quadro de uma plataforma (Android ou iPhone): faixa colorida, etiqueta, aviso e passos."""
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        'style="margin:0 0 16px 0;"><tr>'
        f'<td style="border:1px solid #D5DDEA;border-top:5px solid {cor};border-radius:12px;'
        'background-color:#FFFFFF;padding:16px 16px 6px 16px;">'
        f'<span style="display:inline-block;background-color:{cor};color:#FFFFFF;font-size:11px;'
        "font-weight:700;letter-spacing:1px;text-transform:uppercase;border-radius:20px;"
        f'padding:3px 10px;">{escape(etiqueta)}</span>'
        f'<p style="margin:8px 0 10px 0;font-size:18px;line-height:24px;font-weight:700;color:#0F1B33;">'
        f"{escape(titulo)}</p>"
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        'style="margin:0 0 14px 0;"><tr>'
        '<td style="background-color:#FFF7E0;border-left:3px solid #F4A402;border-radius:6px;'
        'padding:10px 12px;font-size:13px;line-height:19px;color:#6B5200;">'
        f"{escape(explicacao)}</td></tr></table>"
        f"{corpo_html}</td></tr></table>"
    )


def _lista_de_acoes(acoes: list[str]) -> str:
    """Passos curtos, cada um com o número num círculo claro."""
    html = '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
    for posicao, acao in enumerate(acoes, start=1):
        html += (
            "<tr>"
            '<td width="32" valign="top" style="padding:0 0 12px 0;">'
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>'
            '<td width="24" height="24" align="center" valign="middle" bgcolor="#E6EDFB" '
            'style="width:24px;height:24px;border-radius:12px;font-size:13px;line-height:24px;'
            f'font-weight:700;color:{COR_AZUL};">{posicao}</td></tr></table></td>'
            '<td valign="top" style="padding:0 0 12px 0;font-size:14px;line-height:21px;'
            f'color:#2B3647;">{escape(acao)}</td></tr>'
        )
    return html + "</table>"


def _passos_convite(
    botao_texto: str, botao_url: str, pin: str | None, validade: str | None, links_app: tuple
) -> str:
    url_apk, url_web = links_app
    cinza = "margin:0 0 12px 0;font-size:13px;line-height:19px;color:#5B6B85;"
    passo1 = (
        '<p style="margin:0 0 4px 0;font-size:15px;line-height:22px;color:#2B3647;">'
        "Toque no botão e digite o código quando ele pedir. É rapidinho.</p>"
        + _botao(botao_texto, botao_url)
    )
    if pin:
        passo1 += _bloco_pin(pin)
        # O cadastro vale feito pelo link ou pelo app: quem instalou antes usa o código.
        passo1 += (
            '<p style="margin:0 0 12px 0;font-size:14px;line-height:21px;color:#2B3647;'
            'text-align:center;">Já instalou o app? Toque em <strong>Recebi um convite</strong> '
            "e digite o seu e-mail e este código.</p>"
        )
    if validade:
        passo1 += f'<p style="{cinza}text-align:center;">{escape(validade)}</p>'
    android = _cartao_plataforma(
        "Android",
        "#2E9E5B",
        "Android: pelo app",
        "Ainda não temos o registro oficial do app na Play Store. "
        "Por isso você instala o app por um arquivo, em poucos toques.",
        _botao("Baixar o app para Android", url_apk)
        + _lista_de_acoes(
            [
                "Toque no botão acima e baixe o arquivo.",
                "Abra o arquivo baixado. Se o Android avisar sobre fontes desconhecidas, "
                "toque em Configurações e permita a instalação.",
                "Toque em Instalar e depois em Abrir.",
            ]
        ),
    )
    iphone = _cartao_plataforma(
        "iPhone",
        "#1F2937",
        "iPhone: pelo navegador",
        "Ainda não temos a conta da Apple necessária para publicar o app na App Store. "
        "Por isso, no iPhone, você usa o BusKá pelo navegador (Safari), sem instalar nada.",
        _botao("Abrir o BusKá no navegador", url_web)
        + _lista_de_acoes(
            [
                "Toque no botão acima para abrir o BusKá no Safari.",
                "Para ter um ícone na tela inicial, toque em Compartilhar e depois em "
                "Adicionar à Tela de Início.",
            ]
        ),
    )
    passo3 = (
        '<p style="margin:0 0 12px 0;font-size:15px;line-height:22px;color:#2B3647;">'
        "Entre com o e-mail e a senha que você criou no cadastro.</p>"
        f'<p style="{cinza}">Se o app pedir permissão para enviar notificações, aceite. '
        "É assim que você recebe os avisos do ônibus.</p>"
    )
    ajuda = (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        'style="margin:16px 0 20px 0;"><tr>'
        '<td align="center" style="background-color:#EAF0FC;border-radius:12px;padding:16px;'
        'font-size:14px;line-height:21px;color:#2B3647;">'
        '<strong style="color:#0F1B33;">Ficou com dúvida? 💬</strong><br>'
        "Escreva para "
        f'<a href="mailto:contato.buska@gmail.com" style="color:{COR_AZUL};">contato.buska@gmail.com</a>. '
        "Dentro do app, o botão Enviar feedback leva a sua opinião direto para a equipe."
        "</td></tr></table>"
    )
    return (
        passo_numerado(1, "Conclua seu cadastro", passo1)
        + passo_numerado(2, "Instale o BusKá", android + iphone)
        + passo_numerado(3, "Abra o app e entre", passo3)
        + ajuda
        + '<p style="margin:0 0 20px 0;font-size:18px;line-height:26px;font-weight:700;'
        f'color:{COR_AZUL};text-align:center;">Bem-vindo(a) a bordo! 🚌</p>'
    )


def montar_email_html(
    titulo: str,
    preheader: str,
    saudacao: str,
    paragrafos: list[str],
    botao_texto: str,
    botao_url: str,
    pin: str | None = None,
    validade: str | None = None,
    links_app: tuple[str, str] | None = None,
) -> str:
    """Devolve o HTML completo do e-mail. Todo texto recebido é escapado aqui dentro.

    O logo é referenciado por `cid:logo-buska`, anexado por `send_email(logo_inline=True)`.
    """
    texto_paragrafos = ""
    for paragrafo in paragrafos:
        texto_paragrafos += (
            '<p style="margin:0 0 16px 0;font-size:16px;line-height:24px;color:#2B3647;">'
            f"{escape(paragrafo)}</p>"
        )

    if links_app:
        corpo = _passos_convite(botao_texto, botao_url, pin, validade, links_app)
    else:
        corpo = _botao(botao_texto, botao_url)
        if pin:
            corpo += _bloco_pin(pin)
        if validade:
            corpo += (
                '<p style="margin:0 0 16px 0;font-size:14px;line-height:21px;color:#5B6B85;'
                f'text-align:center;">{escape(validade)}</p>'
            )

    url = escape(botao_url)
    return (
        '<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{escape(titulo)}</title></head>"
        f'<body style="margin:0;padding:0;background-color:#F2F5FA;font-family:{FONTE};">'
        '<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:#F2F5FA;'
        f'font-size:1px;line-height:1px;">{escape(preheader)}</div>'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        'bgcolor="#F2F5FA"><tr><td align="center" style="padding:24px 12px;">'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        'style="max-width:600px;background-color:#FFFFFF;border-radius:16px;'
        'overflow:hidden;">'
        # cabeçalho
        f'<tr><td align="center" bgcolor="{COR_AZUL}" style="padding:24px 16px;">'
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>'
        f'<td style="padding-right:12px;"><img src="cid:{LOGO_CID}" width="48" height="48" '
        'alt="BusKá" style="display:block;border:2px solid #FFFFFF;border-radius:12px;"></td>'
        f'<td style="font-size:28px;font-weight:700;color:#FFFFFF;font-family:{FONTE};">'
        f'<span style="color:{AMARELO_CLARO};">Bus</span>Ká</td>'
        "</tr></table></td></tr>"
        # conteúdo
        '<tr><td style="padding:32px 32px 16px 32px;">'
        f'<h1 style="margin:0 0 20px 0;font-size:26px;line-height:32px;color:#0F1B33;">'
        f"{escape(titulo)}</h1>"
        '<p style="margin:0 0 16px 0;font-size:16px;line-height:24px;color:#2B3647;">'
        f"{escape(saudacao)}</p>"
        f"{texto_paragrafos}{corpo}"
        '<p style="margin:0 0 8px 0;font-size:12px;line-height:18px;color:#8593A8;'
        'text-align:center;">Se o botão não funcionar, copie este link e cole no navegador:<br>'
        f'<a href="{url}" style="color:#8593A8;word-break:break-all;">{url}</a></p>'
        "</td></tr>"
        # rodapé
        '<tr><td align="center" style="padding:20px 32px 28px 32px;'
        'border-top:1px solid #E3E8F0;">'
        '<p style="margin:0 0 2px 0;font-size:16px;line-height:22px;font-weight:700;'
        f'color:{MARINHO};"><span style="color:{AMARELO};">Bus</span>Ká</p>'
        '<p style="margin:0 0 8px 0;font-size:12px;line-height:18px;color:#8593A8;">'
        "gestão inteligente do transporte escolar municipal</p>"
        '<p style="margin:0;font-size:12px;line-height:18px;color:#8593A8;">'
        # O remetente é uma caixa lida pela equipe: resposta do aluno chega lá.
        "Dúvidas? É só responder este e-mail.</p>"
        "</td></tr></table></td></tr></table></body></html>"
    )
