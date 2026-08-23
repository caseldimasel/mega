from app.catalog import parse_generic, parse_shopify, search


def _anuncios():
    return [
        parse_generic(
            {
                "ref": "C-1",
                "category": "coche",
                "title": "Citroën 2CV",
                "price": 12000,
                "year": 1979,
                "location": "Cádiz",
            }
        ),
        parse_generic(
            {"ref": "C-2", "tipo": "vehículo", "nombre": "Land Rover Defender", "precio": 42500}
        ),
        parse_generic(
            {"ref": "B-1", "category": "barco", "title": "Beneteau Oceanis", "price": 265000}
        ),
        parse_generic(
            {
                "ref": "B-2",
                "category": "barco",
                "title": "Zodiac Medline",
                "price": 58000,
                "status": "vendido",
            }
        ),
        parse_generic({"ref": "H-1", "tipo": "vivienda", "titulo": "Ático en Cádiz", "precio": None}),
    ]


# --- normalización genérica -------------------------------------------------


def test_normaliza_claves_en_ingles_y_espanol():
    a = parse_generic({"referencia": "X", "titulo": "Cosa", "precio": "1500", "año": "2001"})
    assert (a.ref, a.title, a.price, a.year) == ("X", "Cosa", 1500.0, 2001)


def test_deduce_la_categoria_desde_sinonimos():
    assert parse_generic({"tipo": "vehículo"}).category == "coche"
    assert parse_generic({"tipo": "embarcación"}).category == "barco"
    assert parse_generic({"tipo": "villa"}).category == "propiedad"


def test_los_campos_desconocidos_van_a_details():
    assert parse_generic({"ref": "X", "kilometros": 90000, "vacio": ""}).details == {
        "kilometros": 90000
    }


# --- búsqueda ---------------------------------------------------------------


def test_filtra_por_categoria():
    assert [a.ref for a in search(_anuncios(), category="coche")] == ["C-1", "C-2"]


def test_excluye_lo_vendido():
    assert [a.ref for a in search(_anuncios(), category="barco")] == ["B-1"]


def test_busca_ignorando_acentos():
    assert [a.ref for a in search(_anuncios(), query="citroen")] == ["C-1"]


def test_filtra_por_precio_maximo():
    assert [a.ref for a in search(_anuncios(), category="coche", max_price=20000)] == ["C-1"]


def test_ordena_por_precio_y_deja_los_sin_precio_al_final():
    refs = [a.ref for a in search(_anuncios())]
    assert refs[0] == "C-1"
    assert refs[-1] == "H-1"


# --- salidas para el modelo -------------------------------------------------


def test_linea_para_el_prompt():
    linea = parse_generic(
        {"ref": "C-1", "category": "coche", "title": "2CV", "price": 12000, "year": 1979}
    ).as_prompt_line()
    assert "[C-1] 2CV" in linea and "1979" in linea and "12.000 €" in linea


def test_la_ficha_empieza_por_la_disponibilidad():
    # "¿Sigue disponible?" es la pregunta más frecuente: la respuesta tiene que
    # ser lo primero de la ficha y ser un sí o un no.
    disponible = parse_generic({"ref": "C-1", "title": "2CV", "category": "coche"})
    assert disponible.as_prompt_detail().startswith("DISPONIBILIDAD: SÍ")

    vendido = parse_generic({"ref": "C-1", "title": "2CV", "status": "vendido"})
    detalle = vendido.as_prompt_detail()
    assert detalle.startswith("DISPONIBILIDAD: NO")
    assert "VENDIDO" in detalle


def test_el_reservado_no_se_da_por_vendido_ni_por_libre():
    linea = parse_generic({"ref": "B-2", "status": "reservado"}).linea_disponibilidad
    assert linea.startswith("DISPONIBILIDAD: NO")
    assert "RESERVADO" in linea
    assert "puede liberarse" in linea


def test_se_puede_buscar_incluyendo_lo_no_disponible():
    # Para poder responder "no, ese se vendió" hay que encontrarlo.
    assert search(_anuncios(), query="zodiac") == []
    (encontrado,) = search(_anuncios(), query="zodiac", include_unavailable=True)
    assert encontrado.ref == "B-2"
    assert not encontrado.disponible


def test_la_ficha_marca_lo_que_no_esta_publicado():
    # Si un campo no está, el detalle tiene que decirlo explícitamente: de eso
    # depende que el asistente no se lo invente.
    detalle = parse_generic({"ref": "C-9", "category": "coche", "title": "Sin datos"}).as_prompt_detail()
    assert "Precio: no publicado" in detalle
    assert "Año: no publicado" in detalle
    assert "Ubicación: no publicada" in detalle
    assert "anotar_pregunta_pendiente" in detalle


# --- Shopify ----------------------------------------------------------------


def _producto_shopify(**overrides):
    producto = {
        "id": 111,
        "title": "Porsche 992 GT3 Touring",
        "handle": "porsche-992-gt3-touring",
        "product_type": "Coches",
        "vendor": "Porsche",
        "status": "active",
        "tags": "año:2022, km:9000, ubicacion:Madrid, nacional",
        "body_html": "<p>Unidad <b>impecable</b>.</p><p>Libro de revisiones al día.</p>",
        "variants": [{"sku": "REF-12", "price": "220000.00"}],
    }
    producto.update(overrides)
    return producto


def test_shopify_mapea_los_campos_basicos():
    a = parse_shopify(_producto_shopify(), "sidonia.es")
    assert a.ref == "REF-12"
    assert a.category == "coche"
    assert a.price == 220000.0
    assert a.year == 2022
    assert a.location == "Madrid"
    assert a.url == "https://sidonia.es/products/porsche-992-gt3-touring"
    assert a.status == "disponible"


def test_shopify_convierte_etiquetas_clave_valor_en_datos():
    a = parse_shopify(_producto_shopify(), "sidonia.es")
    assert a.details["km"] == "9000"
    assert a.details["marca"] == "Porsche"
    # Las etiquetas sueltas se conservan juntas.
    assert "nacional" in a.details["etiquetas"]


def test_shopify_limpia_el_html_de_la_descripcion():
    a = parse_shopify(_producto_shopify(), "sidonia.es")
    assert "<b>" not in a.description
    assert "impecable" in a.description
    assert "Libro de revisiones" in a.description


def test_shopify_respeta_las_etiquetas_de_vendido_y_reservado():
    vendido = parse_shopify(_producto_shopify(tags="vendido, año:2022"), "sidonia.es")
    assert vendido.status == "vendido"
    assert not vendido.disponible

    reservado = parse_shopify(_producto_shopify(tags="reservado"), "sidonia.es")
    assert reservado.status == "reservado"
    assert not reservado.disponible


def test_shopify_marca_no_disponible_lo_archivado_y_el_borrador():
    # Si el equipo marca un coche como vendido archivándolo, el asistente tiene
    # que poder decir "ya no está" en vez de "no encuentro ese anuncio".
    archivado = parse_shopify(_producto_shopify(status="archived"), "sidonia.es")
    assert not archivado.disponible
    borrador = parse_shopify(_producto_shopify(status="draft"), "sidonia.es")
    assert not borrador.disponible


def test_shopify_usa_el_stock_solo_si_la_tienda_lleva_inventario():
    agotado = parse_shopify(
        _producto_shopify(
            variants=[{"sku": "R-1", "price": "1", "inventory_management": "shopify",
                       "inventory_quantity": 0}]
        ),
        "",
    )
    assert agotado.status == "vendido"

    # Sin gestión de inventario, la cantidad no significa nada: muchos catálogos
    # de unidades únicas la dejan a cero y siguen a la venta.
    sin_gestion = parse_shopify(
        _producto_shopify(variants=[{"sku": "R-2", "price": "1", "inventory_quantity": 0}]), ""
    )
    assert sin_gestion.disponible


def test_shopify_la_etiqueta_manda_sobre_el_stock():
    # Una etiqueta puesta a mano expresa intención; el stock puede ser ruido.
    reservado = parse_shopify(
        _producto_shopify(
            tags="reservado",
            variants=[{"sku": "R-3", "price": "1", "inventory_management": "shopify",
                       "inventory_quantity": 5}],
        ),
        "",
    )
    assert reservado.status == "reservado"


def test_shopify_extrae_las_caracteristicas_de_la_descripcion():
    # Muchas fichas llevan la hoja de características en el cuerpo del anuncio,
    # no en etiquetas ni metafields.
    a = parse_shopify(
        _producto_shopify(
            tags="",
            body_html=(
                "<p>Kilómetros: 28.000</p>"
                "<p>Color: Azul Zafiro</p>"
                "<p>Cambio: Manual 6 velocidades</p>"
                "<p>Año: 2019</p>"
                "<p>Ubicación: Sevilla</p>"
                "<p>Una unidad excepcional, cuidada al detalle.</p>"
            ),
        ),
        "sidonia.es",
    )
    assert a.details["kilometros"] == "28.000"
    assert a.details["color"] == "Azul Zafiro"
    assert a.details["cambio"] == "Manual 6 velocidades"
    # Año y ubicación tienen campo propio y salen de details.
    assert a.year == 2019
    assert a.location == "Sevilla"
    # La prosa no se confunde con un dato.
    assert not any("excepcional" in str(v) for v in a.details.values())


def test_shopify_lee_los_metafields():
    a = parse_shopify(
        _producto_shopify(
            metafields=[
                {"key": "numero_propietarios", "value": "2"},
                {"key": "libro_revisiones", "value": "Completo, sellado en oficial"},
                {"key": "vacio", "value": ""},
            ]
        ),
        "",
    )
    assert a.details["numero propietarios"] == "2"
    assert a.details["libro revisiones"] == "Completo, sellado en oficial"
    assert "vacio" not in a.details


def test_shopify_recoge_opciones_y_fotos():
    a = parse_shopify(
        _producto_shopify(
            options=[
                {"name": "Title", "values": ["Default Title"]},
                {"name": "Color", "values": ["Rojo", "Negro"]},
            ],
            images=[{"src": "a.jpg"}, {"src": "b.jpg"}, {"src": "c.jpg"}],
        ),
        "",
    )
    assert a.details["color"] == "Rojo, Negro"
    assert a.details["fotos publicadas"] == 3
    # La opción "Title / Default Title" de Shopify es ruido, no un dato.
    assert "title" not in a.details


def test_la_etiqueta_gana_al_dato_de_la_descripcion():
    # Lo que el equipo pone a mano en una etiqueta es más fiable que lo que
    # quedó escrito en el cuerpo del anuncio hace meses.
    a = parse_shopify(
        _producto_shopify(tags="ubicacion:Madrid", body_html="<p>Ubicación: Sevilla</p>"),
        "",
    )
    assert a.location == "Madrid"


def test_shopify_cae_al_handle_si_no_hay_sku():
    a = parse_shopify(_producto_shopify(variants=[{"price": "1000"}]), "sidonia.es")
    assert a.ref == "porsche-992-gt3-touring"


def test_shopify_deduce_barco_y_propiedad():
    barco = parse_shopify(_producto_shopify(product_type="Embarcaciones"), "")
    assert barco.category == "barco"
    casa = parse_shopify(_producto_shopify(product_type="Propiedades"), "")
    assert casa.category == "propiedad"
