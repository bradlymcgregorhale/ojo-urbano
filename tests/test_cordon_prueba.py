import unittest
from unittest.mock import patch

from PIL import Image
import prueba_completo as prueba


class DetalleCordonTest(unittest.TestCase):
    def test_decision_con_las_dos_lecturas_de_la_foto(self):
        cordon = 'reparacion_cordon'
        sol = 'openai/gpt-6.2-sol'
        foto = Image.new('RGB', (200, 150))
        for decision, previa, esperado in [
            ('obra', False, True), ('sin_obra', True, False),
            ('duda', True, True), ('duda', False, False), (None, True, False),
        ]:
            with self.subTest(decision=decision, previa=previa):
                def leer(modelo, texto, vistas, etapa, *args, **kwargs):
                    confirmadas = {}
                    if etapa == 'decision':
                        confirmadas = {cordon: 'Fractura en el borde.', 'barrido': 'Tierra.'}
                    if etapa == 'inicio' and previa:
                        confirmadas = {cordon: 'Se ve una rotura.'}
                    return {'confirmadas': confirmadas, 'dudosas': {}}
                with patch.object(prueba, '_leer', side_effect=leer), patch.object(
                        prueba, '_detalle_cordon', return_value=(decision, 'Detalle revisado.')):
                    fuentes, dudas, _ = prueba.clasificar(
                        foto, {}, (cordon, 'barrido'), (sol, 'lector', 'apoyo'))
                self.assertIn('barrido', fuentes)
                self.assertEqual(cordon in fuentes, esperado)
                self.assertEqual(cordon in dudas, not esperado)

    def test_ubicacion_invalida_termina_antes_del_recorte(self):
        foto = Image.new('RGB', (64, 64))
        for punto in ['{}', '{"x": true, "y": 0}', '{"x": 1001, "y": 200}']:
            with self.subTest(punto=punto), patch.object(
                    prueba.V, '_llamar', return_value=punto) as pedir, patch.object(prueba.modos, 'fallo') as fallo:
                decision, _ = prueba._detalle_cordon(foto, 'sol')
                self.assertIsNone(decision)
                pedir.assert_called_once()
                fallo.assert_called_once_with('prueba_cordon_posicion')

    def test_cano_delante_del_cordon_con_frente_conservado(self):
        foto = Image.new('RGB', (64, 64))
        for estado, esperado in [('superficie_o_junta', 'sin_obra'), ('no_evaluable', 'duda')]:
            lectura = {'evaluacion': estado, 'evidencia': 'El caño está delante de ese tramo.'}
            with self.subTest(estado=estado), patch.object(
                    prueba.revision_cordon, 'consultar_frente', return_value=lectura), patch.object(
                    prueba.V, '_llamar') as pedir:
                decision, evidencia = prueba._detalle_cordon(foto, 'sol', 'Armazón tubular entre las cajas.')
                self.assertEqual((decision, evidencia), (esperado, lectura['evidencia']))
                pedir.assert_not_called()
