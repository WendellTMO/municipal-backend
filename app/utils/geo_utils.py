"""Geospatial utility functions for calculating distances and coordinate math."""

import math


def calcular_distancia_metros(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calcula a distância em metros entre duas coordenadas geográficas (Fórmula de Haversine)."""
    R = 6371000
    phi1, phi2 = math.radians(float(lat1)), math.radians(float(lat2))
    delta_phi = math.radians(float(lat2) - float(lat1))
    delta_lambda = math.radians(float(lon2) - float(lon1))
    a = (
        math.sin(delta_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2.0) ** 2
    )
    return R * (2 * math.atan2(math.sqrt(a), math.sqrt(1 - a)))


def distancia_ate_trajeto_metros(
    latitude: float, longitude: float, trajeto: list[tuple[float, float]]
) -> float | None:
    """Menor distância em metros do ponto até a linha que liga, em ordem, os pontos do trajeto.

    Sem pontos devolve None. As ruas se afastam da linha reta entre dois pontos, então serve para
    perguntas de ordem de grandeza (está na cidade da rota?), não para dizer em que rua alguém está.
    """
    if not trajeto:
        return None
    metros_por_grau = 111320.0
    escala_lon = math.cos(math.radians(float(latitude)))

    def plano(lat: float, lon: float) -> tuple[float, float]:
        return (
            (float(lon) - float(longitude)) * escala_lon * metros_por_grau,
            (float(lat) - float(latitude)) * metros_por_grau,
        )

    pontos = [plano(lat, lon) for lat, lon in trajeto]
    if len(pontos) == 1:
        return math.hypot(pontos[0][0], pontos[0][1])
    menor = float("inf")
    for i in range(len(pontos) - 1):
        ax, ay = pontos[i]
        bx, by = pontos[i + 1]
        dx, dy = bx - ax, by - ay
        tamanho2 = dx * dx + dy * dy
        # O ponto está na origem do plano; t é onde a perpendicular cai no segmento (0 a 1).
        t = 0.0 if tamanho2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / tamanho2))
        menor = min(menor, math.hypot(ax + t * dx, ay + t * dy))
    return menor
