# Sidonia — Asistente comercial de WhatsApp

Atiende WhatsApp como un asesor comercial de Sidonia, no como una FAQ:

- **Compradores** — responde sobre los anuncios publicados con datos leídos en
  vivo de Shopify, organiza visitas, recoge ofertas y anota lo que haya que
  consultar al propietario.
- **Vendedores** — explica el modelo a éxito, recoge los pocos datos necesarios
  para una primera valoración y traslada la oportunidad al equipo.

Lo que no puede prometer, no lo promete: ni confirma visitas, ni acepta ofertas,
ni gestiona reservas, ni da datos bancarios, ni inventa un porcentaje de
comisión. Todo eso lo deriva a una persona.

## Cómo está montado

```
WhatsApp  ──►  Cloud Run  ──►  Claude ──┬──► Shopify        anuncios publicados
                   │                    ├──► knowledge/*.md cómo funciona Sidonia
                   │                    └──► ficha          lo que ya sabe del cliente
                   ├──► Firestore       historial + ficha por número
                   ├──► WhatsApp equipo avisos de lead, visita, oferta, consulta
                   └──► LEADS_WEBHOOK   los mismos eventos, al dashboard
```

| Fichero | Qué hace |
|---|---|
| `app/prompt.py` | **El prompt maestro.** Identidad, tono, flujos y límites |
| `app/tools.py` | Las 7 herramientas del asistente |
| `app/agent.py` | Bucle de conversación con Claude |
| `app/main.py` | Webhook de Meta: firma, deduplicación, respuesta 200 inmediata |
| `app/catalog.py` | Anuncios: Shopify, API del dashboard o JSON local |
| `app/leads.py` | Avisos al equipo y envío de eventos al dashboard |
| `app/conversations.py` | Historial y ficha por número (memoria o Firestore) |
| `knowledge/*.md` | **Los datos de Sidonia.** Se edita sin tocar código |

### Las herramientas

| Herramienta | Para qué |
|---|---|
| `buscar_anuncios` | Qué hay publicado que encaje con lo que pide |
| `ver_anuncio` | Ficha completa de UN anuncio — única fuente válida de datos |
| `actualizar_ficha` | Guarda lo que va sabiendo: activo, ubicación, precio, `lead_score` |
| `anotar_pregunta_pendiente` | «Se lo preguntamos al propietario» → tarea real para el equipo |
| `solicitar_visita` | Día y franja propuestos; **no** confirma la visita |
| `registrar_oferta` | Recoge la oferta y avisa; **no** la acepta ni la rechaza |
| `escalar_a_humano` | Reserva, pago, negociación, conflicto → persona, y el bot calla |

La **ficha** es lo que evita el efecto formulario: si el cliente ya dijo que
tiene un 992 GT3 de 2022 con 9.000 km en Madrid, eso queda guardado y no se
vuelve a preguntar, aunque el historial se haya recortado. Sobrevive incluso a
la caducidad de la conversación.

---

## ⚠️ Antes de dar el número a un cliente real

`knowledge/` tiene huecos marcados `<< >>`. Mientras sigan así, el asistente
dirá «lo confirmo con el equipo» en lugar de responder — que es lo correcto,
pero no resuelve.

Lo urgente:

1. **Teléfono, dirección y horario** (`01-sidonia.md`).
2. Transporte, garantías y parte de pago (`03-comprar-en-sidonia.md`).

### «¿Sigue disponible?»

Es la pregunta más frecuente y el asistente la responde con un sí o un no
leídos de Shopify, nunca de memoria. Para que funcione, **el estado en Shopify
tiene que reflejar la realidad**:

| Cómo lo marcáis en Shopify | Qué responde |
|---|---|
| Etiqueta `vendido` | «Ese se vendió» + alternativas |
| Etiqueta `reservado` | «Está reservado, hay una señal; puede liberarse» |
| Producto archivado o borrador | «Ya no está a la venta» |
| Stock a 0 *con* inventario activado | «Se vendió» |
| Stock a 0 *sin* inventario activado | Sigue disponible (se ignora) |

El catálogo se lee **sin filtrar por estado**, a propósito: si sólo trajéramos
los productos activos, un coche vendido no aparecería y el bot diría «no
encuentro ese anuncio» en lugar de «se vendió». La caché es de 5 minutos
(`CATALOG_TTL_SECONDS`), así que marcar algo como vendido tarda como mucho eso
en reflejarse.

### Financiación

**No hay.** La mayoría son coches muy antiguos y no son financiables. Si el
coche es más moderno, el asistente dice que se puede *valorar* con el equipo —
no que sí la haya. Nunca menciona entidades, plazos, cuotas ni tipos.

### La comisión

Ya está recogida en `02-vender-con-sidonia.md`: **6–10 % en coches y
embarcaciones**, y **en torno al 3 % en propiedades**. El asistente comunica el
rango, nunca un porcentaje cerrado para un activo concreto — el exacto se
determina en la valoración y queda en el contrato. Si el cliente presiona por
una cifra firme, escala a una persona.

El 3 % de propiedades está marcado como **orientativo**, no como tarifa: el bot
lo presenta como aproximado y a confirmar. Cuando lo tengáis decidido, quitad
esa marca del fichero de conocimiento. Hay tests que fallan si alguien convierte
cualquiera de los dos en una cifra cerrada sin querer.

```bash
curl https://TU-SERVICIO.run.app/health
# → {"huecos_sin_rellenar": 12, "catalogo": "shopify", "anuncios": 34, ...}
```

Lo que **ya está** recogido y el asistente sí explica: trabajo a éxito, sin
cobro por desplazamiento ni grabación, comisión sobre el precio final, 60 días
de exclusividad y contrato firmado antes de publicar nada.

---

## Conectar Shopify

Hace falta una app privada (*Settings → Apps → Develop apps*) con el scope
**`read_products`**, y su Admin API access token en `SHOPIFY_ACCESS_TOKEN`.

El mapeo de un producto a un anuncio es:

| Campo del anuncio | De dónde sale en Shopify |
|---|---|
| Referencia | SKU de la primera variante; si no hay, el `handle` |
| Tipo | `product_type` (Coches / Embarcaciones / Propiedades) o etiquetas |
| Título y precio | `title` y precio de la primera variante |
| Descripción | `body_html`, limpiado de HTML |
| URL | `SHOPIFY_PUBLIC_DOMAIN/products/{handle}` |
| Marca | `vendor` |

### De dónde saca los datos de cada coche

El asistente busca las características en **cuatro sitios**, y le vale
cualquiera — no hace falta que reorganicéis la tienda:

1. **Etiquetas `clave:valor`** — lo más fiable, porque se ponen a mano:
   ```
   año:2022, km:9000, ubicacion:Madrid, eslora:18 m, habitaciones:5, nacional
   ```
   Las sueltas (`nacional`) se agrupan como «etiquetas».

2. **Metafields** — si ahí tenéis la hoja de características, activad
   `SHOPIFY_FETCH_METAFIELDS=true`. Cuesta una llamada extra por producto (van
   en tandas de 8 para respetar el límite de Shopify), por eso no está activo
   por defecto.

3. **Líneas de la descripción** con forma `Kilómetros: 28.000`, `Color: Azul`,
   `Cambio: Manual`. Se extraen automáticamente del cuerpo del anuncio. La
   prosa no se confunde con datos: una línea que acaba en punto se ignora.

4. **La descripción completa** (hasta 3.500 caracteres), que el modelo lee
   entera. Aunque no detecte una línea como dato, la respuesta suele estar ahí.

Además recoge opciones del producto (color, acabado), variantes con sus
precios, número de fotos publicadas y el `vendor` como marca.

Si el mismo dato aparece en varios sitios, **manda la etiqueta**: es lo que
alguien puso a mano, frente a lo que quedó escrito en el anuncio hace meses.

Las etiquetas `vendido` y `reservado` sacan el anuncio de los resultados de
búsqueda, pero sigue consultable por referencia para poder decir que ya no está
disponible.

> Este mapeo está hecho sobre la estructura estándar de Shopify. Si vuestros
> anuncios usan metafields o una organización distinta, hay que ajustar
> `parse_shopify()` en `app/catalog.py` — decidme cómo los tenéis montados.

Sin Shopify, el bot usa `CATALOG_API_URL` y, en su defecto, `data/catalog.json`
(hay un ejemplo en `data/catalog.example.json`).

---

## Preguntas pendientes y leads

Casi todo lo que preguntan está en la web. Cuando algo no está, la respuesta
preferida es **proponer una visita**: con el propietario delante se resuelven
todas las dudas de golpe. El asistente no la empuja cuando el cliente sólo
quiere un dato, o cuando está lejos y necesita saberlo antes de desplazarse —
ahí sí anota la consulta.

Cuando dice «se lo preguntamos al propietario», llama a
`anotar_pregunta_pendiente` y eso genera un aviso real:

```
❓ CONSULTAR AL PROPIETARIO — REF-12

Preguntar al propietario si el embrague del Ferrari Roma REF-12 se cambió y cuándo.
El cliente espera respuesta.
—
Cliente: Pablo (+34600111222)
Tipo: comprador
Activo: Ferrari Roma 2021
Prioridad: 🔴 muy_alta
Abrir chat: https://wa.me/34600111222
```

El mismo evento se envía como JSON a `LEADS_WEBHOOK_URL` si la configuráis, para
que quede registrado en el dashboard en vez de vivir sólo en un chat. El payload
lleva `tipo` (`oferta`/`visita`/`escalado`/`pregunta`), `telefono`, `ficha` y los
campos propios del evento.

**Un escalado silencia al bot** durante `HANDOFF_MUTE_MINUTES` (60 por defecto),
para que no se meta en medio mientras atiende una persona. Una visita o una
pregunta pendiente **no** lo silencian: el equipo las resuelve en paralelo y el
asistente sigue pudiendo responder otras dudas.

---

## Puesta en marcha

### 1. Alta en Meta (WhatsApp Cloud API)

1. Crea una app en [developers.facebook.com](https://developers.facebook.com/apps)
   de tipo **Business** y añádele el producto **WhatsApp**.
2. En *WhatsApp → API Setup*, apunta el **Phone number ID**.
3. Da de alta el número definitivo. **Tiene que ser un número que no esté ya en
   WhatsApp normal ni en WhatsApp Business** — si lo está, primero hay que
   borrar esa cuenta.
4. Crea un **token permanente**: *Business Settings → Usuarios → Usuarios de
   sistema* → usuario con rol de administrador sobre la app → *Generar token*
   con los permisos `whatsapp_business_messaging` y
   `whatsapp_business_management`. El token de la pantalla de API Setup caduca
   en 24 h y no vale para producción.
5. Copia la **clave secreta de la aplicación** (*Configuración → Básica*).

### 2. Secretos en Google Cloud

```bash
PROJECT_ID=tu-proyecto
SECRETS="whatsapp-verify-token whatsapp-access-token whatsapp-app-secret anthropic-api-key shopify-access-token"

for s in $SECRETS; do
  gcloud secrets create "$s" --project "$PROJECT_ID" --replication-policy=automatic
done

printf '%s' 'VALOR' | gcloud secrets versions add whatsapp-access-token \
  --project "$PROJECT_ID" --data-file=-

NUM=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')
for s in $SECRETS; do
  gcloud secrets add-iam-policy-binding "$s" --project "$PROJECT_ID" \
    --member="serviceAccount:${NUM}-compute@developer.gserviceaccount.com" \
    --role=roles/secretmanager.secretAccessor
done
```

`whatsapp-verify-token` es una cadena que eliges tú; sólo la usa Meta al dar de
alta el webhook.

### 3. Desplegar

```bash
export PROJECT_ID=tu-proyecto
export WHATSAPP_PHONE_NUMBER_ID=123456789012345
export HANDOFF_NUMBERS=34600111222,34600333444   # sin '+'
export SHOPIFY_SHOP=sidonia.myshopify.com
export SHOPIFY_PUBLIC_DOMAIN=sidonia.es
./scripts/deploy.sh
```

### 3.5. Comprobar antes de desplegar

```bash
python scripts/preflight.py
```

Valida **de verdad** contra cada servicio, no sólo que las variables existan:
llama a Meta con el token (y distingue el token temporal de 24 h, que es el
error más común), carga el catálogo y cuenta lo que ve, hace una llamada real a
Claude, y lista los huecos de `knowledge/`. Devuelve código de salida distinto
de cero si algo impediría funcionar.

También mide **la calidad de los datos**, que es lo que decide si el asistente
puede responder o se queda en «lo consulto con el equipo»:

```
✅ Origen: shopify — 34 anuncios, 31 disponibles
·  Por categoría: barco: 4, coche: 25, propiedad: 2
·  Datos por anuncio (media): 6.2 características + descripción
⚠️  22/31 anuncios sin ubicación — añade la etiqueta «ubicacion:Madrid»
⚠️  3/31 anuncios casi sin información: el asistente no podrá responder mucho
    más que el precio. Son los que conviene completar primero.
```

Para ver exactamente qué información tiene el asistente sobre un coche:

```bash
python scripts/preflight.py --anuncio REF-12
```

Vuelca la ficha tal y como la recibe el modelo. Es la forma más rápida de
saber si el mapeo de Shopify está cogiendo bien vuestros datos.

### 4. Conectar el webhook

En *WhatsApp → Configuration → Webhook*:

- **Callback URL**: `https://TU-SERVICIO.run.app/webhook`
- **Verify token**: el valor de `whatsapp-verify-token`
- Suscríbete al campo **`messages`** (si no lo marcas, no llega nada).

```bash
gcloud run services logs read sidonia-whatsapp-bot --region europe-southwest1 --limit 50
```

---

## Desarrollo local

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

cp .env.example .env    # rellena las claves
cp data/catalog.example.json data/catalog.json

set -a && source .env && set +a
uvicorn app.main:app --reload --port 8080
```

Con `DRY_RUN=true` no envía nada a WhatsApp: escribe en el log lo que habría
mandado. Es la forma de probar el prompt sin gastar mensajes.

Para que Meta llegue a tu máquina, expón el puerto con un túnel
(`cloudflared tunnel --url http://localhost:8080`) y usa esa URL como callback
en una app de pruebas.

### Tests

```bash
pytest
```

68 pruebas sobre la lógica pura: firma del webhook, parseo de mensajes, troceo,
mapeo de Shopify, filtros del catálogo, recorte del historial, construcción de
los avisos al equipo, y coherencia entre el prompt y las herramientas (que el
prompt no cite una herramienta que no existe, y que no haya herramientas que
nunca se expliquen).

---

## Cosas que conviene saber

**Ventana de 24 h.** WhatsApp sólo deja escribir texto libre en las 24 h
siguientes al último mensaje del cliente. El asistente siempre responde dentro
de esa ventana. Sí afecta al aviso al equipo: si el comercial no ha escrito al
bot en 24 h, el aviso falla. Por eso existe `HANDOFF_TEMPLATE_NAME` — crea una
plantilla de utilidad en Meta y pon ahí su nombre.

**Coste.** Se paga a Meta por conversación y a Anthropic por tokens. El prompt
maestro es largo (~4.000 tokens) pero va con caché de contexto: a partir del
segundo mensaje cuesta ~10 % de lo que costaría sin ella. Editar `prompt.py` o
`knowledge/` invalida esa caché en el siguiente despliegue, lo cual es normal.
`CLAUDE_MODEL` permite cambiar de modelo sin tocar código.

**Escalado.** Con `CONVERSATION_BACKEND=memory` y más de una instancia, cada
instancia tendría un historial distinto y el asistente parecería desmemoriado.
En Cloud Run usa `firestore` (es lo que hace `deploy.sh`).

**Audios y fotos.** No se procesan: pide que se lo escriban. Transcribir notas
de voz es un añadido razonable más adelante — en venta de coches y barcos la
gente manda muchas.

**Privacidad.** El historial caduca a las 24 h. La ficha del cliente se conserva
para no repetir preguntas. El prompt prohíbe pedir o repetir DNI, cuentas
bancarias y tarjetas.
