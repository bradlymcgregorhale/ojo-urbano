import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

from eval.vision.consumo import conciliar


def caso(id_foto, pedidos, **datos):
    return {
        "id": id_foto, "modo": "prueba", "modo_version": "version-de-prueba",
        "entrada": "ojo_urbano", "pedidos": pedidos,
        "esperado": {"recoleccion": True, "retiro_poda": None},
        "etiquetas": ["recoleccion"], **datos,
    }


def uso(pedido, generacion, costo, **datos):
    return {
        "evento": "openrouter_uso", "pedido": pedido, "id": generacion, "cost": costo,
        "etapa": "prueba_decision", "intento": 1, **datos,
    }


def recibo(generacion, costo):
    return {"data": {"id": generacion, "total_cost": costo}}


def caso_con_recuento(esperado, problema, revision=None, **datos):
    respuesta = {"modo": "prueba", "modo_version": "version-de-prueba",
                 "problemas": [problema], "verificacion_escombros": revision,
                 "consumo_api": {"pedido": "web", "intentos": 1}, **datos}
    return {"id": "a", "entrada": "ojo_urbano", "modo": respuesta["modo"],
            "modo_version": respuesta["modo_version"], "esperado": {"retiro_escombros": True},
            "recuento_esperado": esperado, "respuestas": [respuesta]}


class PruebaConsumo(unittest.TestCase):
    def test_extrae_los_pedidos_y_las_etiquetas_de_los_dos_recorridos(self):
        base = {"id": "a", "modo": "prueba", "modo_version": "v", "esperado": {"recoleccion": True}}
        metadatos = {"modo": "prueba", "modo_version": "v"}
        cola = metadatos | {"estado": "en_cola", "consumo_api": {"pedido": "web", "intentos": None}}
        clasificacion = metadatos | {"problemas": [{"key": "recoleccion"}]}
        web = clasificacion | {"consumo_api": {"pedido": "web", "intentos": 2}}
        bot = clasificacion | {"consumo_api": {"pedido": "bot", "intentos": 1}}
        eventos = [uso("web", "1", .007), uso("web", "2", .002), uso("bot", "3", .0091)]
        casos = [
            base | {"entrada": "ojo_urbano", "respuestas": [cola, {"estado": "listo", "resultado": web}]},
            base | {"entrada": "bacollab", "respuestas": [None, {"detail": "respuesta interrumpida"}, bot]},
        ]
        resumen, (primero, segundo) = conciliar(casos, eventos)
        self.assertEqual(resumen["casos_conciliados"], 1)
        self.assertEqual(resumen["casos_con_consumo_pendiente"], 1)
        self.assertEqual(resumen["casos_con_diferencias"], 0)
        self.assertEqual(primero["costo_conocido_usd"], "0.009")
        self.assertEqual(segundo["costo_conocido_usd"], "0.0091")
        self.assertEqual(segundo["respuestas_sin_traza"], 2)
        self.assertFalse(segundo["conciliado"])

    def test_exigir_recibos_deja_la_foto_pendiente_hasta_conciliar_todos_sus_cargos(self):
        casos = [caso("a", {"p": 2}, foto_sha256="a" * 64)]
        eventos = [uso("p", "g1", .003), uso("p", "g2", .001, intento=2)]
        recibos = [recibo("g1", .003), recibo("g2", .001)]
        for cantidad in (0, 1, 2):
            with self.subTest(cantidad=cantidad):
                resumen, [fila] = conciliar(casos, eventos, recibos[:cantidad], exigir_recibos=True)
                self.assertEqual(fila["foto_conciliada"], cantidad == 2)
                self.assertEqual(fila["costo_conocido_usd"], "0.004")
                self.assertEqual(fila["pedidos"][0]["generaciones_con_recibo"], cantidad)
                self.assertEqual(resumen["maximo_conciliado_usd"], "0.004" if cantidad == 2 else None)

    def test_un_caso_sin_verificacion_o_con_otro_modo_no_se_puntua(self):
        metadatos = {"modo": "prueba", "modo_version": "v"}
        referencia = metadatos | {"id": "a", "entrada": "ojo_urbano", "esperado": {"recoleccion": True}}
        salida = metadatos | {"problemas": [], "verificacion_activa": False,
                             "consumo_api": {"pedido": "web", "intentos": 0}}
        [detalle] = conciliar([referencia | {"respuestas": [salida]}], [])[1]
        self.assertTrue(detalle["conciliado"])
        self.assertIsNone(detalle["diferencias"])
        with self.assertRaisesRegex(ValueError, "otro modo o versión"):
            conciliar([referencia | {"respuestas": [salida | {"modo_version": "otra"}]}], [])

    def test_una_respuesta_de_cache_sin_el_origen_del_caso_no_acredita_el_costo(self):
        meta = {"modo": "prueba", "modo_version": "v"}
        caso = meta | {"id": "foto", "entrada": "bacollab", "esperado": {"recoleccion": True}}
        copia = meta | {"problemas": [{"key": "recoleccion"}], "costo_api": .011,
                       "consumo_api": {"pedido": "copia", "intentos": 0, "origen_cache": "original"}}
        resumen, [detalle] = conciliar([caso | {"respuestas": [copia]}], [])
        self.assertFalse(detalle["conciliado"])
        self.assertEqual(detalle["pedidos"][0]["origen_cache"], "original")
        self.assertEqual(detalle["diferencias"], [])
        self.assertIsNone(resumen["maximo_conciliado_usd"])

    def test_la_cache_no_duplica_el_cargo_ni_lo_atribuye_a_otro_recorrido(self):
        meta = {"modo": "prueba", "modo_version": "v"}
        base = meta | {"id": "foto", "esperado": {}}
        inicio = meta | {"estado": "en_cola", "consumo_api": {"pedido": "original", "intentos": None}}
        original = meta | {"problemas": [], "consumo_api": {"pedido": "original", "intentos": 1}}
        copia = meta | {"problemas": [], "costo_api": .0076,
                       "consumo_api": {"pedido": "copia", "intentos": 0, "origen_cache": "original"}}
        uso_original = [uso("original", "g1", None)]
        recibos = [recibo("g1", .0076)]
        for mismo_caso in (True, False):
            with self.subTest(mismo_caso=mismo_caso):
                web = base | {"entrada": "ojo_urbano", "respuestas": [inicio, original]}
                bot = base | {"entrada": "bacollab", "respuestas": [copia]}
                casos = [web]
                if mismo_caso:
                    web["respuestas"].append(copia)
                else:
                    casos.append(bot)
                resumen, detalle = conciliar(casos, uso_original, recibos)
                self.assertTrue(detalle[0]["conciliado"])
                self.assertEqual(detalle[0]["costo_conocido_usd"], "0.0076")
                self.assertEqual(resumen["casos_con_consumo_pendiente"], 0 if mismo_caso else 1)
                if not mismo_caso:
                    self.assertFalse(detalle[1]["conciliado"])
                    self.assertEqual(detalle[1]["costo_conocido_usd"], "0")

    def test_presupuesto_y_etiquetas_se_puntuan_por_separado(self):
        casos = [
            caso("correcta", {"p1": 2, "p2": 1}),
            caso("diferente", {"p3": 1}, entrada="bacollab", etiquetas=["retiro_poda"]),
            caso("pendiente", {"p4": 2, "p5": None}, etiquetas=None),
        ]
        apoyo = uso("p1", "g2", .0012, etapa="prueba_contenedores", finish_reason="length")
        eventos = [
            uso("p1", "g1", .007), apoyo, apoyo,
            uso("p2", "g3", .0019, error="RespuestaNoUtilizableError"),
            uso("p3", "g4", .01), uso("p4", "g5", .006),
            uso("p4", None, None, intento=2, error="TimeoutError"),
            uso("p5", "g6", 0), uso("fuera-del-banco", "g7", .7),
        ]
        resumen, detalles = conciliar(casos, eventos)
        self.assertEqual(resumen, {
            "casos": 3, "casos_conciliados": 2, "casos_con_consumo_pendiente": 1,
            "casos_sobre_el_tope": 1, "casos_sin_puntuar": 1, "casos_con_diferencias": 1,
            "diferencias_de_etiqueta": 1, "maximo_conciliado_usd": "0.0101",
        })
        self.assertEqual(detalles[0]["costo_conocido_usd"], "0.0101")
        self.assertEqual(detalles[0]["diferencias"], [])
        self.assertEqual(detalles[1]["diferencias"], ["recoleccion"])
        self.assertFalse(detalles[1]["supera_tope"])
        self.assertFalse(detalles[2]["conciliado"])
        self.assertIsNone(detalles[2]["diferencias"])

    def test_suma_la_misma_foto_entre_rutas_y_versiones(self):
        huella = "a" * 64
        casos = [caso("a", {"web": 1}, foto_sha256=huella),
                 caso("b", {"bot": 1}, foto_sha256=huella, entrada="bacollab"),
                 caso("a", {"nuevo": 1}, foto_sha256=huella, modo_version="actual"),
                 caso("c", {"otra": 1}, foto_sha256="b" * 64)]
        eventos = [uso("web", "g1", .006), uso("bot", "g2", .002),
                   uso("nuevo", "g3", .003), uso("otra", "g4", .009)]
        resumen, filas = conciliar(casos, eventos)
        self.assertEqual(resumen["maximo_conciliado_usd"], "0.011")
        self.assertEqual(resumen["fotos_con_huella"], 2)
        self.assertEqual(resumen["casos_sobre_el_tope"], 0)
        self.assertEqual(resumen["fotos_sobre_el_tope"], 1)
        self.assertEqual([r["foto_supera_tope"] for r in filas], [True, True, True, False])
        self.assertEqual([r["foto_costo_conocido_usd"] for r in filas], ["0.011"] * 3 + ["0.009"])
        self.assertTrue(all(r["diferencias"] == [] for r in filas))

        resumen, filas = conciliar(casos, [e for e in eventos if e["pedido"] != "bot"])
        self.assertEqual(resumen["fotos_con_consumo_pendiente"], 1)
        self.assertEqual(resumen["maximo_conciliado_usd"], "0.009")
        self.assertEqual([r["foto_conciliada"] for r in filas], [False, False, False, True])

    def test_cache_cruzada_exige_la_misma_huella_modo_y_version(self):
        huella = "a" * 64
        original = caso("web", {"origen": 1}, foto_sha256=huella)
        copia = {"id": "bot", "entrada": "bacollab", "modo": "prueba",
                 "modo_version": original["modo_version"], "foto_sha256": huella}
        for ajuste in ({}, {"foto_sha256": "b" * 64}, {"modo_version": "otra"}, {"modo": "alto"}):
            with self.subTest(ajuste=ajuste):
                entrada = copia | ajuste
                entrada["respuestas"] = [
                    {"modo": entrada["modo"], "modo_version": entrada["modo_version"],
                     "consumo_api": {"pedido": "copia", "intentos": 0, "origen_cache": "origen"}}]
                resumen, (_, fila) = conciliar([original, entrada], [uso("origen", "g", .0076)])
                self.assertEqual(fila["conciliado"], not ajuste)
                self.assertEqual(fila["costo_conocido_usd"], "0")
                self.assertEqual(resumen["maximo_conciliado_usd"], None if ajuste and "foto_sha256" not in ajuste
                                 else "0.0076")

    def test_huella_invalida_no_acredita_cargos_de_la_misma_foto(self):
        with self.assertRaisesRegex(ValueError, "foto_sha256"):
            conciliar([caso("a", {"p": 0}, foto_sha256="inválida")], [])

    def test_recuento_con_diferencias_aunque_acierten_la_categoria_y_el_costo(self):
        escombros = {"key": "retiro_escombros"}
        for esperado, publicado in (({"bolsas": 0}, escombros | {"bolsas": None}),
                                    ({"bolsas": None}, escombros),
                                    ({"bolsas": 0}, escombros | {"bolsas": False})):
            with self.subTest(esperado=esperado, publicado=publicado):
                resumen, [foto] = conciliar([caso_con_recuento(esperado, publicado)], [uso("web", "g", .009)])
                self.assertTrue(foto["conciliado"])
                self.assertEqual(foto["diferencias"], [])
                self.assertEqual(foto["diferencias_recuento"], ["bolsas"])
                self.assertEqual(resumen["casos_con_diferencias_recuento"], 1)

    def test_recuento_acepta_rangos_y_cantidad_nula_con_minimo_corrobado(self):
        problema = {"key": "retiro_escombros", "bolsas": None}
        revision = {"bolsas_minimo": 13, "bolsas_recuento_completo": False}
        for intervalo, diferencias in (([5, None], []), ([12, 15], []), ([14, None], ["bolsas_minimo"])):
            with self.subTest(intervalo=intervalo):
                esperado = {"bolsas": None, "bolsas_minimo": intervalo, "bolsas_recuento_completo": False}
                [foto] = conciliar([caso_con_recuento(esperado, problema, revision)], [uso("web", "g", .009)])[1]
                self.assertEqual(foto["diferencias_recuento"], diferencias)
                self.assertEqual(foto["recuento_observado"], revision | {"bolsas": None})

    def test_recuento_exige_dos_fuentes_si_la_referencia_lo_pide(self):
        problema = {"key": "retiro_escombros", "bolsas": None}
        esperado = {"bolsas_minimo": 5, "bolsas_fuentes": 2}
        for campos, diferencias in (({}, ["bolsas_fuentes"]), ({"bolsas_fuentes": 1}, ["bolsas_fuentes"]),
                                    ({"bolsas_fuentes": 2}, [])):
            with self.subTest(campos=campos):
                revision = {"bolsas_minimo": 5, "bolsas_recuento_completo": False, **campos}
                [foto] = conciliar([caso_con_recuento(esperado, problema, revision)], [uso("web", "g", .009)])[1]
                self.assertEqual(foto["diferencias_recuento"], diferencias)
                self.assertEqual(foto["diferencias"], [])

    def test_minimo_de_bolsas_con_material_sin_confirmar(self):
        revision = {"bolsas_minimo": 5, "bolsas_recuento_completo": False, "bolsas_fuentes": 2}
        datos = caso_con_recuento(revision, {"key": "recoleccion"}, revision)
        _, [foto] = conciliar([datos], [uso("web", "g", .004)])
        self.assertEqual(foto["recuento_observado"], revision)
        self.assertEqual(foto["diferencias_recuento"], [])
        self.assertEqual(foto["diferencias"], ["retiro_escombros"])

    def test_recuento_sin_analisis_verificado_no_se_puntua(self):
        problema = {"key": "retiro_escombros", "bolsas": None}
        datos = caso_con_recuento({"bolsas": None}, problema, verificacion_activa=False)
        resumen, [foto] = conciliar([datos], [uso("web", "g", .009)])
        self.assertIsNone(foto["diferencias_recuento"])
        self.assertIsNone(foto["recuento_observado"])
        self.assertEqual(resumen["casos_sin_puntuar_recuento"], 1)

    def test_un_analisis_parcial_no_acredita_etiquetas_o_recuento_aunque_coincidan(self):
        problema = {"key": "retiro_escombros", "bolsas": 0}
        datos = caso_con_recuento({"bolsas": 0}, problema, analisis_estado="parcial", verificacion_activa=True)
        resumen, [foto] = conciliar([datos], [uso("web", "g", .009)])
        self.assertIsNone(foto["diferencias"])
        self.assertIsNone(foto["diferencias_recuento"])
        self.assertIsNone(foto["recuento_observado"])
        self.assertEqual(resumen["casos_sin_puntuar"], 1)
        self.assertEqual(resumen["casos_sin_puntuar_recuento"], 1)
        self.assertTrue(foto["conciliado"])
        self.assertEqual(foto["costo_conocido_usd"], "0.009")

    def test_etiquetas_recuento_y_respaldo_usan_la_misma_respuesta_completa(self):
        problema = {"key": "retiro_escombros", "bolsas": 0}
        respaldo = {"key": "retiro_escombros", "respaldo_visual": "compatible"}
        datos = caso_con_recuento({"bolsas": 0}, problema, analisis_estado="completo",
                                  categorias_contexto=[respaldo], verificacion_activa=True)
        datos["contexto_esperado"] = {"categorias_contexto": {"retiro_escombros": "compatible"}}
        original, = datos["respuestas"]
        for estado, activa in (("parcial", True), ("sin_verificacion", False), ("completo", False)):
            with self.subTest(estado=estado, activa=activa):
                incompleta = original | {"problemas": [], "categorias_contexto": [],
                                         "analisis_estado": estado, "verificacion_activa": activa,
                                         "consumo_api": {"pedido": "segundo", "intentos": int(activa)}}
                eventos = [uso("web", "g1", .009)]
                if activa:
                    eventos.append(uso("segundo", "g2", .001))
                caso = datos | {"respuestas": [original, incompleta]}
                [foto] = conciliar([caso], eventos)[1]
                self.assertEqual(foto["diferencias"], [])
                self.assertEqual(foto["diferencias_recuento"], [])
                self.assertEqual(foto["diferencias_contexto"], [])
                self.assertEqual(foto["costo_conocido_usd"], "0.010" if activa else "0.009")

    def test_respaldos_y_servicios_se_puntuan_aparte_del_costo_y_las_etiquetas(self):
        esperado = {"categorias_contexto": {"retiro_muebles": "neutral", "ocupacion_comercial": None},
                    "solicitudes_sugeridas": ["reparacion_vereda", "barrido"], "reclamo_foto_estado": None}
        categorias = [{"key": "retiro_muebles", "respaldo_visual": "neutral"},
                      {"key": "reparacion_vereda", "respaldo_visual": "compatible"}]
        respuesta = {
            "modo": "prueba", "modo_version": "v", "analisis_estado": "completo",
            "problemas": [{"key": "retiro_muebles"}, {"key": "reparacion_vereda"}],
            "categorias_contexto": categorias,
            "solicitudes_sugeridas": {"servicios": ["barrido", "reparacion_vereda"]},
            "consumo_api": {"pedido": "web", "intentos": 1},
        }
        base = {"id": "a", "entrada": "trabajos", "modo": "prueba", "modo_version": "v",
                "esperado": {"retiro_muebles": True, "reparacion_vereda": True}}
        alternativa = respuesta | {
            "categorias_contexto": [categorias[0] | {"respaldo_visual": "compatible"}, categorias[1]],
            "solicitudes_sugeridas": {"servicios": ["retiro_muebles"]},
            "reclamo_foto": {"estado": "no_corresponde"},
        }
        for resultado, diferencias in (
            (respuesta, []),
            (alternativa, ["categorias_contexto.retiro_muebles", "solicitudes_sugeridas", "reclamo_foto_estado"]),
            (respuesta | {"analisis_estado": "parcial"}, None),
            (respuesta | {"categorias_contexto": [categorias[0] | {"respaldo_visual": None}]}, None),
        ):
            with self.subTest(diferencias=diferencias):
                caso = base | {"contexto_esperado": esperado, "respuestas": [{"resultado": resultado}]}
                resumen, [foto] = conciliar([caso], [uso("web", "g", .009)])
                self.assertEqual(foto["diferencias"], None if resultado.get("analisis_estado") == "parcial" else [])
                self.assertEqual(foto["costo_conocido_usd"], "0.009")
                self.assertEqual(foto["diferencias_contexto"], diferencias)
                self.assertEqual(resumen["casos_sin_puntuar_contexto"], int(diferencias is None))
                self.assertEqual(resumen["casos_con_diferencias_contexto"], int(bool(diferencias)))
        parcial = {"categorias_contexto": {"ocupacion_comercial": None}}
        _, [foto] = conciliar([base | {"contexto_esperado": parcial, "respuestas": [alternativa]}],
                              [uso("web", "g", .009)])
        self.assertEqual(foto["contexto_observado"], parcial)
        self.assertEqual(foto["diferencias_contexto"], [])
        with self.assertRaisesRegex(ValueError, "respaldos válidos"):
            conciliar([base | {"contexto_esperado": {"categorias_contexto": {"barrido": True}},
                              "respuestas": [respuesta]}], [uso("web", "g", .009)])

    def test_un_importe_conocido_puede_superar_el_tope_aunque_falten_cargos(self):
        [foto] = conciliar([caso("a", {"p": 2})], [uso("p", "g", .010000001)])[1]
        self.assertFalse(foto["conciliado"])
        self.assertTrue(foto["supera_tope"])

    def test_conserva_el_minimo_sin_id_y_no_duplica_una_copia_identificada(self):
        casos = [caso("a", {"p": 2})]
        decision = uso("p", "g", .009, modelo="laboratorio/decision")
        apoyo = uso("p", None, .0012, modelo="laboratorio/retiros", etapa="prueba_retiros")
        resumen, [foto] = conciliar(casos, [apoyo, decision, apoyo])
        self.assertEqual(foto["costo_conocido_usd"], "0.0102")
        self.assertEqual(foto["pedidos"][0]["costo_sin_generacion_usd"], "0.0012")
        self.assertEqual(foto["pedidos"][0]["generaciones_con_importe"], 1)
        self.assertFalse(foto["conciliado"])
        self.assertTrue(foto["supera_tope"])
        self.assertEqual(resumen["casos_sobre_el_tope"], 1)

        copia = apoyo | {"id": "g2", "cost": None}
        for eventos in ([apoyo, decision, copia], [copia, apoyo, decision]):
            [foto] = conciliar(casos, eventos, [recibo("g2", .0012)])[1]
            self.assertEqual(foto["costo_conocido_usd"], "0.0102")
            self.assertNotIn("costo_sin_generacion_usd", foto["pedidos"][0])
            self.assertEqual(foto["pedidos"][0]["generaciones_con_recibo"], 1)
            self.assertFalse(foto["conciliado"])

    def test_no_suma_dos_cargos_sin_id_que_pueden_ser_el_mismo_intento(self):
        casos = [caso("a", {"p": 2})]
        apoyo = uso("p", None, .0012, modelo="laboratorio/retiros", etapa="prueba_retiros")
        [foto] = conciliar(casos, [apoyo, apoyo | {"cost": .0013}])[1]
        self.assertEqual(foto["costo_conocido_usd"], "0.0013")
        [foto] = conciliar(casos, [apoyo, uso("p", "legado", .0012)])[1]
        self.assertEqual(foto["costo_conocido_usd"], "0.0012")
        self.assertFalse(foto["conciliado"])

    def test_recibo_completa_el_cargo_de_una_respuesta_fallida(self):
        casos = [caso("a", {"p": 2})]
        eventos = [uso("p", "decision", .009),
                   uso("p", "apoyo", None, etapa="prueba_retiros", finish_reason="length")]
        facturas = [recibo("decision", .009), recibo("apoyo", .00101), recibo("apoyo", .00101),
                    recibo("fuera-del-banco", .008)]
        [antes] = conciliar(casos, eventos)[1]
        self.assertFalse(antes["conciliado"])
        resumen, [foto] = conciliar(casos, eventos, facturas)
        self.assertTrue(foto["conciliado"])
        self.assertTrue(foto["supera_tope"])
        self.assertEqual(resumen["maximo_conciliado_usd"], "0.01001")
        self.assertEqual(foto["pedidos"][0]["generaciones_con_recibo"], 2)

    def test_recibo_sin_vinculo_no_cubre_un_intento_sin_identificador(self):
        casos = [caso("a", {"p": 1})]
        eventos = [uso("p", None, None, error="TimeoutError")]
        [foto] = conciliar(casos, eventos, [recibo("sin-vinculo", .002)])[1]
        self.assertFalse(foto["conciliado"])
        self.assertEqual(foto["costo_conocido_usd"], "0")
        self.assertEqual(foto["pedidos"][0]["generaciones_con_recibo"], 0)

    def test_rechaza_importes_de_recibo_incompatibles(self):
        casos = [caso("a", {"p": 1})]
        eventos = [uso("p", "g", .008)]
        with self.assertRaisesRegex(ValueError, "difiere del registro"):
            conciliar(casos, eventos, [recibo("g", .009)])
        with self.assertRaisesRegex(ValueError, "recibos con importes distintos"):
            conciliar(casos, eventos, [recibo("g", .008), recibo("g", .009)])

    def test_recibo_truncado_conserva_la_precision_del_registro_de_uso(self):
        casos = [caso("a", {"p": 1})]
        cobrado = uso("p", "g", .0003728375)
        sin_importe = cobrado | {"cost": None}
        factura = recibo("g", .000372837)
        for eventos in ([cobrado, sin_importe], [sin_importe, cobrado]):
            with self.subTest(eventos=eventos):
                _, [foto] = conciliar(casos, eventos, [factura])
                self.assertTrue(foto["conciliado"])
                self.assertEqual(foto["costo_conocido_usd"], "0.0003728375")
                self.assertEqual(foto["pedidos"][0]["generaciones_con_recibo"], 1)
        with self.assertRaisesRegex(ValueError, "difiere del registro"):
            conciliar(casos, [cobrado], [recibo("g", .0003728369)])
        with self.assertRaisesRegex(ValueError, "tiene importes distintos"):
            conciliar(casos, [cobrado, cobrado | {"cost": .0003728376}], [factura])

    def test_descarta_importes_invalidos_y_detecta_dos_cargos_para_la_misma_generacion(self):
        casos = [caso("a", {"p": 1, "q": 1})]
        for costo in (None, -1, True, "0.01", float("inf"), float("nan")):
            with self.subTest(costo=costo):
                [foto] = conciliar(casos, [uso("p", "g", costo)])[1]
                self.assertEqual(foto["costo_conocido_usd"], "0")
                self.assertFalse(foto["conciliado"])
        for incompatible in (uso("p", "g", .004), uso("q", "g", .005)):
            with self.assertRaises(ValueError):
                conciliar(casos, [uso("p", "g", .005), incompatible])

    def test_cli_acumula_reenvios_de_la_misma_foto_en_distintos_manifiestos(self):
        with tempfile.TemporaryDirectory() as raiz:
            base = Path(raiz)
            cmd = [sys.executable, "-m", "eval.vision.consumo"]
            for n, costo in enumerate((.006, .005)):
                pedido = f"pedido-{n}"
                envio = caso("foto", {pedido: 1}, foto_sha256="a" * 64)
                manifiesto = base / f"casos-{n}.json"
                manifiesto.write_text(json.dumps({"casos": [envio]}))
                log = base / f"uso-{n}.log"
                log.write_text(json.dumps(uso(pedido, f"g{n}", costo)))
                cmd.extend(["--casos", str(manifiesto), "--uso", str(log)])
            detalle = base / "detalle.json"
            salida = subprocess.run([*cmd, "--detalle", str(detalle)], capture_output=True, text=True)
            self.assertEqual(salida.returncode, 1, salida.stderr)
            resumen = json.loads(salida.stdout)
            self.assertEqual((resumen["casos_conciliados"], resumen["fotos_sobre_el_tope"]), (2, 1))
            self.assertEqual([r["foto_costo_conocido_usd"] for r in json.loads(detalle.read_text())], ["0.011"] * 2)

            duplicado = base / "duplicado.json"
            salida = subprocess.run([*cmd, "--casos", str(manifiesto), "--detalle", str(duplicado)],
                                    capture_output=True, text=True)
            self.assertEqual(salida.returncode, 2)
            self.assertIn("Cada pedido debe pertenecer a un solo caso", salida.stderr)
            self.assertFalse(duplicado.exists())

    def test_cli_conserva_la_precision_y_no_sobrescribe_el_detalle(self):
        with tempfile.TemporaryDirectory() as raiz:
            base = Path(raiz)
            manifiesto, log, detalle = (base / n for n in ("casos.json", "uso.log", "detalle.json"))
            manifiesto.write_text(json.dumps({"casos": [caso("foto-privada", {"p": 1})]}))
            linea = json.dumps(uso("p", "g", None)).replace('"cost": null', '"cost": 0.010000000000000001')
            log.write_text("INFO: listo\n" + linea + "\n")
            cmd = [sys.executable, "-m", "eval.vision.consumo",
                   "--casos", str(manifiesto), "--uso", str(log), "--detalle", str(detalle)]
            salida = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(salida.returncode, 1, salida.stderr)
            self.assertNotIn("foto-privada", salida.stdout)
            self.assertEqual(json.loads(salida.stdout)["casos_sobre_el_tope"], 1)
            self.assertEqual(stat.S_IMODE(detalle.stat().st_mode), 0o600)
            original = detalle.read_text()
            self.assertEqual(subprocess.run(cmd, capture_output=True).returncode, 2)
            self.assertEqual(detalle.read_text(), original)
