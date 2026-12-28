"""Un juego de fotos por vehículo: atribución, desenfoque y sello, sin red ni pesos."""
import json
import unittest
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw

import separador_vehiculos as S
import vehiculo_lote as L
import verificador as V

ANCHO, ALTO = 900, 1200


def _silueta(caja, tam=(ANCHO, ALTO)):
    m = np.zeros((tam[1], tam[0]), dtype=bool)
    m[caja[1]:caja[3], caja[0]:caja[2]] = True
    return m


def _vehiculo(caja, clase="motorcycle", confianza=.99, mascara=None):
    return {"caja": list(caja), "clase": clase, "confianza": confianza,
            "mascara": _silueta(caja) if mascara is None else mascara}


def _chapa(caja, patente=None):
    return {"caja": list(caja), "ancho_px": caja[2] - caja[0], "confianza_deteccion": .9,
            "patente": patente, "legible": patente is not None, "motivo": None}


def _foto():
    """Damero fino: cualquier desenfoque le cambia el contraste."""
    y, x = np.indices((ALTO, ANCHO))
    return Image.fromarray((((x // 4 + y // 4) % 2) * 255).astype("uint8")).convert("RGB")


def _contraste(img, caja):
    return float(np.asarray(img.crop(caja).convert("L"), dtype=float).std())


def _grupo(*marcas, reportado=True, infracciones=("vereda",), contenedor="no_se_ve"):
    return {"marcas": list(marcas), "reportado": reportado, "tipo": "moto", "color": "negra",
            "infracciones": list(infracciones), "contenedor": contenedor, "motivo": "moto en la vereda"}


# Escena, primer plano de cada chapa y otra escena desde el lado opuesto.
SEPARADAS = [[_vehiculo((100, 300, 400, 900)), _vehiculo((500, 300, 800, 850))],
             [_vehiculo((50, 50, 850, 1150))],
             [_vehiculo((50, 50, 850, 1150))],
             [_vehiculo((100, 300, 420, 900)), _vehiculo((500, 300, 800, 820)), _vehiculo((820, 100, 890, 200), "car")]]
CHAPAS = [[], [_chapa((200, 600, 600, 900), "A111AAA")], [_chapa((200, 600, 600, 900), "A222BBB")],
          [_chapa((120, 500, 180, 540)), _chapa((520, 500, 580, 540))]]
BUENA = {"vehiculos": [_grupo("1A", "2A", "4B"), _grupo("1B", "3A", "4A")]}


def _analizar(lecturas, separadas=SEPARADAS, chapas=CHAPAS):
    fotos = [_foto() for _ in separadas]
    turno = iter(chapas)
    respuestas = {f"t/{i}": r for i, r in enumerate(lecturas)}

    def llamar(modelo, mensajes, **_):
        r = respuestas[modelo]
        if isinstance(r, Exception):
            raise r
        return json.dumps(r)

    with (mock.patch.object(S, "separar", return_value=separadas),
          mock.patch.object(L.patentes, "leer_chapas", side_effect=lambda img: next(turno)),
          mock.patch.object(V, "_llamar", side_effect=llamar)):
        return L.analizar(fotos, "motos mal estacionadas", modelos=list(respuestas))


def _abrir(b64):
    import base64
    import io
    return Image.open(io.BytesIO(base64.b64decode(b64)))


class Atribucion(unittest.TestCase):
    def test_dos_motos_salen_con_sus_fotos(self):
        r = _analizar([BUENA, BUENA])
        self.assertEqual({v["patente"]: [f["foto"] for f in v["fotos"]] for v in r["vehiculos"]},
                         {"A111AAA": [0, 1, 3], "A222BBB": [0, 2, 3]})
        self.assertTrue(all(v["reportado"] and v["infracciones"] == ["vereda"] and not v["dudoso"]
                            for v in r["vehiculos"]))

    def test_si_los_lectores_no_coinciden_la_foto_no_se_atribuye(self):
        cruzada = {"vehiculos": [_grupo("1B", "2A", "4B"), _grupo("1A", "3A", "4A")]}
        r = _analizar([BUENA, cruzada])
        self.assertEqual({v["patente"]: [f["foto"] for f in v["fotos"]] for v in r["vehiculos"]},
                         {"A111AAA": [1, 3], "A222BBB": [2, 3]})

    def test_una_lectura_no_junta_dos_patentes(self):
        r = _analizar([{"vehiculos": [_grupo("1A", "1B", "2A", "3A", "4A", "4B")]}] * 2)
        self.assertEqual({v["patente"]: [f["foto"] for f in v["fotos"]] for v in r["vehiculos"]},
                         {"A111AAA": [1], "A222BBB": [2]})

    def test_un_solo_lector_queda_dudoso_y_sin_lectores_mandan_las_chapas(self):
        r = _analizar([BUENA, OSError("caído")])
        self.assertTrue(all(v["dudoso"] and len(v["fotos"]) == 3 for v in r["vehiculos"]))
        r = _analizar([OSError("caído"), OSError("caído")])
        self.assertEqual([[f["foto"] for f in v["fotos"]] for v in r["vehiculos"]], [[1], [2]])
        self.assertEqual(r["lecturas"], 0)
        # Cualquier auto estacionado tiene chapa: sin lectores ninguno está denunciado.
        self.assertFalse(any(v["reportado"] for v in r["vehiculos"]))

    def test_en_empate_se_informa_pero_queda_dudoso(self):
        chapas = [[_chapa((150, 500, 330, 560), "A111AAA")]]
        si, no = ({"vehiculos": [_grupo("1A", reportado=x)]} for x in (True, False))
        r = _analizar([si, no], SEPARADAS[:1], chapas)
        self.assertEqual([(v["reportado"], v["dudoso"]) for v in r["vehiculos"]], [(True, True)])

    def test_el_auto_del_fondo_no_es_un_reporte(self):
        chapas = [[_chapa((520, 500, 700, 560), "AB123CD"), _chapa((150, 500, 330, 560), "A111AAA")]]
        lectura = {"vehiculos": [_grupo("1A"), _grupo("1B", reportado=False, infracciones=())]}
        r = _analizar([lectura, lectura], SEPARADAS[:1], chapas)
        self.assertEqual({v["patente"]: v["reportado"] for v in r["vehiculos"]}, {"A111AAA": True, "AB123CD": False})

    def test_la_moto_denunciada_sin_chapa_se_informa_aparte(self):
        lectura = {"vehiculos": [_grupo("1A"), _grupo("1B")]}
        r = _analizar([lectura, lectura], SEPARADAS[:1], [[_chapa((150, 500, 330, 560), "A111AAA")]])
        self.assertEqual([(v["patente"], v["marcas"], len(v["fotos"])) for v in r["vehiculos"]],
                         [("A111AAA", ["1A"], 1), (None, ["1B"], 1)])

    def test_conflicto_de_una_letra_se_conserva_solo_para_revision(self):
        grande = dict(_chapa((150, 500, 337, 560)), lecturas={"a": "ABC123", "b": "ADC123"})
        chica = _chapa((220, 500, 285, 535))
        lectura = {"vehiculos": [dict(_grupo("1A", "2A", "3A"), patente="ABC123")]}
        salida = _analizar([lectura, lectura], SEPARADAS[:3], [[grande], [chica], []])
        vehiculo, = salida["vehiculos"]
        self.assertIsNone(vehiculo["patente"])
        primera, segunda, tercera = vehiculo["fotos"]
        self.assertEqual(primera["lecturas_pendientes"], ["ABC123", "ADC123"])
        self.assertEqual(segunda["lecturas_pendientes"], [])
        self.assertEqual(tercera["lecturas_pendientes"], [])
        self.assertTrue(all(not f["chapa_visible"] and not f["recorte_chapa"] for f in vehiculo["fotos"]))

    def test_no_se_mezclan_las_alternativas_de_dos_vehiculos(self):
        a = dict(_chapa((150, 500, 330, 560)), lecturas={"a": "A111AAA", "b": "A112AAA"})
        b = dict(_chapa((520, 500, 700, 560)), lecturas={"a": "A222BBB", "b": None})
        lectura = {"vehiculos": [_grupo("1A"), _grupo("1B")]}
        salida = _analizar([lectura, lectura], SEPARADAS[:1], [[a, b]])
        self.assertEqual({v["marcas"][0]: v["fotos"][0]["lecturas_pendientes"]
                          for v in salida["vehiculos"]},
                         {"1A": ["A111AAA", "A112AAA"], "1B": ["A222BBB"]})
        self.assertTrue(all(v["patente"] is None for v in salida["vehiculos"]))

    def test_dos_chapas_del_mismo_recorte_no_son_alternativas(self):
        a = dict(_chapa((150, 500, 330, 560)), lecturas={"a": "A111AAA"})
        b = dict(_chapa((150, 600, 330, 660)), lecturas={"b": "A222BBB"})
        lectura = {"vehiculos": [_grupo("1A")]}
        vehiculo, = _analizar([lectura, lectura], SEPARADAS[:1], [[a, b]])["vehiculos"]
        self.assertIsNone(vehiculo["patente"])
        self.assertEqual(vehiculo["fotos"][0]["lecturas_pendientes"], [])

    def test_los_lectores_del_lote_corroboran_una_chapa_dudosa(self):
        def probar(*leidas):
            dudosa = dict(_chapa((200, 600, 600, 900)), lecturas={"ocr_local": None, "a": "A222BBB"})
            lecturas = [{"vehiculos": [dict(_grupo("1A"), patente=p)]} for p in leidas]
            return _analizar(lecturas, SEPARADAS[2:3], [[dudosa]])["vehiculos"][0]["patente"]
        self.assertEqual(probar("A222BBB", None), "A222BBB")
        self.assertIsNone(probar("A222BBB", "A232BBB"))
        self.assertIsNone(probar(None, "no se lee"))


class Desenfoque(unittest.TestCase):
    def test_la_otra_moto_y_su_chapa_no_se_ven(self):
        r = _analizar([BUENA, BUENA])
        for v in r["vehiculos"]:
            foto = _abrir(next(f for f in v["fotos"] if f["foto"] == 0)["imagen"])
            propia, ajena = ((150, 400, 350, 800), (550, 400, 750, 800))
            if v["patente"] == "A222BBB":
                propia, ajena = ajena, propia
            self.assertGreater(_contraste(foto, propia), 90)
            self.assertLess(_contraste(foto, ajena), 25)
        ultima = _abrir(r["vehiculos"][0]["fotos"][-1]["imagen"])
        self.assertLess(_contraste(ultima, (830, 110, 880, 190)), 25)
        self.assertLess(_contraste(ultima, (125, 505, 175, 535)), 25)

    def test_superpuestas_se_tapa_la_silueta_y_no_el_rectangulo(self):
        atras = _silueta((100, 300, 600, 700)) & ~_silueta((400, 400, 800, 900))
        separadas = [[_vehiculo((400, 400, 800, 900)), _vehiculo((100, 300, 600, 700), mascara=atras)]]
        chapas = [[_chapa((450, 700, 650, 780), "A222BBB"), _chapa((150, 500, 330, 560), "A111AAA")]]
        lectura = {"vehiculos": [_grupo("1A"), _grupo("1B")]}
        r = _analizar([lectura, lectura], separadas, chapas)
        adelante = _abrir(next(v for v in r["vehiculos"] if v["patente"] == "A222BBB")["fotos"][0]["imagen"])
        self.assertGreater(_contraste(adelante, (410, 410, 590, 690)), 90)
        self.assertLess(_contraste(adelante, (140, 340, 360, 660)), 25)

    def test_en_un_primer_plano_una_deteccion_encimada_no_tapa_el_vehiculo(self):
        separadas = [[_vehiculo((50, 50, 850, 1150), confianza=.9), _vehiculo((600, 800, 890, 1190), "bicycle", .5)]]
        r = _analizar([{"vehiculos": [_grupo("1A"), _grupo("1B", reportado=False)]}] * 2, separadas,
                      [[_chapa((200, 600, 600, 900), "A111AAA")]])
        self.assertGreater(_contraste(_abrir(r["vehiculos"][0]["fotos"][0]["imagen"]), (620, 820, 840, 1140)), 90)

    def test_un_vehiculo_solo_no_se_toca(self):
        r = _analizar([{"vehiculos": [_grupo("1A")]}] * 2, [SEPARADAS[1]], [CHAPAS[1]])
        self.assertFalse(r["vehiculos"][0]["fotos"][0]["desenfocada"])

    def test_chapa_legible_sin_vehiculo_reconocido(self):
        r = _analizar([{"vehiculos": [_grupo("1A")]}] * 2, [[]], [CHAPAS[1]])
        self.assertEqual(r["vehiculos"][0]["patente"], "A111AAA")

    def test_detecciones_repetidas_del_mismo_vehiculo_se_juntan(self):
        unidas = S.unir_repetidas([_vehiculo((100, 100, 500, 900)), _vehiculo((90, 200, 300, 600), confianza=.5),
                                   _vehiculo((600, 100, 800, 900))])
        self.assertEqual([d["caja"] for d in unidas], [[90, 100, 500, 900], [600, 100, 800, 900]])


class Lectura(unittest.TestCase):
    def test_marcas_inventadas_o_repetidas_se_descartan(self):
        g = L._normalizar({"vehiculos": [_grupo("1A", "9Z"), _grupo("1A", "1B", infracciones=("vereda", "volando"),
                                                                    contenedor="cerca")]}, {"1A", "1B"})
        self.assertEqual([sorted(x["marcas"]) for x in g], [["1A"], ["1B"]])
        self.assertEqual((g[1]["infracciones"], g[1]["contenedor"]), (["vereda"], None))

    def test_infraccion_de_un_solo_lector_queda_en_duda(self):
        otra = {"vehiculos": [_grupo("1A", "2A", "4B", infracciones=("vereda", "cordon_amarillo")),
                              _grupo("1B", "3A", "4A")]}
        v = _analizar([BUENA, otra])["vehiculos"][0]
        self.assertEqual((v["infracciones"], v["infracciones_en_duda"]), (["vereda"], ["cordon_amarillo"]))


class Sello(unittest.TestCase):
    def test_la_franja_va_debajo_y_la_foto_queda_igual(self):
        img = _foto()
        sellada = L.sellar(img, ["Calle Ejemplo 123, CABA", "01/02/2026 10:30 hs"])
        self.assertEqual(sellada.width, ANCHO)
        self.assertGreater(sellada.height, ALTO)
        self.assertEqual(sellada.crop((0, 0, ANCHO, ALTO)).tobytes(), img.tobytes())
        self.assertGreater(_contraste(sellada, (0, ALTO, ANCHO, sellada.height)), 5)

    def test_un_texto_largo_entra_en_el_ancho(self):
        sellada = L.sellar(Image.new("RGB", (400, 400)), ["AV. PRESIDENTE ROQUE SÁENZ PEÑA 1234, CIUDAD DE BUENOS AIRES"])
        borde = np.asarray(sellada.convert("L"))[400:, -4:]
        self.assertLess(int(borde.max()), 60)


if __name__ == "__main__":
    unittest.main()
