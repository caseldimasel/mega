from app.catalog import parse_product, search


def _productos():
    return [
        parse_product(
            {
                "ref": "C-1",
                "category": "coche",
                "title": "Citroën 2CV",
                "price": 12000,
                "year": 1979,
                "location": "Cádiz",
            }
        ),
        parse_product(
            {"ref": "C-2", "tipo": "vehículo", "nombre": "Land Rover Defender", "precio": 42500}
        ),
        parse_product(
            {"ref": "B-1", "category": "barco", "title": "Beneteau Oceanis", "price": 265000}
        ),
        parse_product(
            {
                "ref": "B-2",
                "category": "barco",
                "title": "Zodiac Medline",
                "price": 58000,
                "status": "vendido",
            }
        ),
        parse_product({"ref": "H-1", "tipo": "vivienda", "titulo": "Ático en Cádiz", "precio": None}),
    ]


def test_normaliza_claves_en_ingles_y_espanol():
    producto = parse_product({"referencia": "X", "titulo": "Cosa", "precio": "1500", "año": "2001"})
    assert producto.ref == "X"
    assert producto.title == "Cosa"
    assert producto.price == 1500.0
    assert producto.year == 2001


def test_deduce_la_categoria_desde_sinonimos():
    assert parse_product({"tipo": "vehículo"}).category == "coche"
    assert parse_product({"tipo": "embarcación"}).category == "barco"
    assert parse_product({"tipo": "vivienda"}).category == "casa"


def test_los_campos_desconocidos_van_a_details():
    producto = parse_product({"ref": "X", "kilometros": 90000, "vacio": ""})
    assert producto.details == {"kilometros": 90000}


def test_filtra_por_categoria():
    refs = [p.ref for p in search(_productos(), category="coche")]
    assert refs == ["C-1", "C-2"]


def test_excluye_lo_vendido():
    refs = [p.ref for p in search(_productos(), category="barco")]
    assert refs == ["B-1"]


def test_busca_ignorando_acentos():
    refs = [p.ref for p in search(_productos(), query="citroen")]
    assert refs == ["C-1"]


def test_filtra_por_precio_maximo():
    refs = [p.ref for p in search(_productos(), category="coche", max_price=20000)]
    assert refs == ["C-1"]


def test_ordena_por_precio_y_deja_los_sin_precio_al_final():
    refs = [p.ref for p in search(_productos())]
    assert refs[0] == "C-1"
    assert refs[-1] == "H-1"


def test_linea_para_el_prompt():
    producto = parse_product(
        {"ref": "C-1", "category": "coche", "title": "2CV", "price": 12000, "year": 1979}
    )
    linea = producto.as_prompt_line()
    assert "[C-1] 2CV" in linea
    assert "1979" in linea
    assert "12.000 €" in linea
