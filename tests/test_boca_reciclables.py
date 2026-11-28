import unittest

from PIL import Image, ImageDraw
import prueba_completo as prueba


class BocaReciclablesTest(unittest.TestCase):
    def foto(self, superior, inferior, plastico='seagreen'):
        imagen = Image.new('RGB', (500, 320), plastico)
        dibujo = ImageDraw.Draw(imagen)
        dibujo.rectangle((70, 135, 430, 190), fill='#242424')
        dibujo.polygon([(202, 135), (217, 135-superior), (265, 135-superior), (280, 135)], fill='#242424')
        dibujo.polygon([(202, 190), (217, 190+inferior), (265, 190+inferior), (280, 190)], fill='#242424')
        return imagen

    def test_molde_con_rebaje_en_ambos_bordes(self):
        self.assertTrue(prueba._tiene_boca_moldeada(self.foto(8, 8)))

    def test_hueco_simple_muesca_unilateral_y_otro_material(self):
        for foto in [self.foto(0, 0), self.foto(0, 8), self.foto(8, 0), self.foto(8, 8, 'gray')]:
            with self.subTest():
                self.assertFalse(prueba._tiene_boca_moldeada(foto))

    def test_preserva_el_dano_en_otra_pieza(self):
        boca = 'La boca de carga del contenedor verde tiene bordes rotos.'
        self.assertTrue(prueba._solo_bordes_de_boca(boca, []))
        for otra in ['La tapa está quebrada.', 'La boca está deformada y falta el pedal.']:
            with self.subTest(otra=otra):
                self.assertFalse(prueba._solo_bordes_de_boca(boca + ' ' + otra, []))
                for estado in ['confirmadas', 'dudosas']:
                    previa = {estado: {'reparacion_contenedor': otra}}
                    self.assertFalse(prueba._solo_bordes_de_boca(boca, [previa]))
