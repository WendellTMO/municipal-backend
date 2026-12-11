from app.utils.geo_utils import calcular_distancia_metros, distancia_ate_trajeto_metros

# Duas paradas 1 km uma da outra, na mesma longitude.
TRAJETO = [(-7.2300, -35.88), (-7.2390, -35.88)]


def test_sem_pontos_nao_ha_distancia():
    assert distancia_ate_trajeto_metros(-7.23, -35.88, []) is None


def test_um_ponto_so_vira_distancia_ate_o_ponto():
    esperado = calcular_distancia_metros(-7.23, -35.88, -7.24, -35.88)
    assert abs(distancia_ate_trajeto_metros(-7.23, -35.88, [(-7.24, -35.88)]) - esperado) < 5


def test_em_cima_do_trajeto_a_distancia_e_zero():
    assert distancia_ate_trajeto_metros(-7.2345, -35.88, TRAJETO) < 1


def test_ao_lado_do_segmento_mede_a_perpendicular():
    # 0,009 grau de longitude, a esta latitude, são uns 990 m.
    d = distancia_ate_trajeto_metros(-7.2345, -35.871, TRAJETO)
    assert 950 < d < 1030


def test_depois_da_ultima_parada_mede_ate_a_ponta_do_segmento():
    d = distancia_ate_trajeto_metros(-7.2490, -35.88, TRAJETO)
    esperado = calcular_distancia_metros(-7.2490, -35.88, -7.2390, -35.88)
    assert abs(d - esperado) < 10


def test_escolhe_o_segmento_mais_perto_num_trajeto_com_curva():
    trajeto = [(-7.23, -35.88), (-7.24, -35.88), (-7.24, -35.87)]
    # Em cima do segundo segmento (leste-oeste a -7.24).
    assert distancia_ate_trajeto_metros(-7.24, -35.875, trajeto) < 1
