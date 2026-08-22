# Sidonia · Agente de WhatsApp

Atiende automáticamente el WhatsApp de Sidonia: contesta a quien quiere **comprar**,
a quien quiere **vender** y a quien pide **información**, consulta el catálogo real
de Shopify, guarda cada contacto en el dashboard y pasa la conversación a un
comercial en cuanto la cosa se pone seria (precio, financiación, reservas).

---

## ⚠️ Antes de nada: el iPad no va a hacer de servidor

Esto cambia el plan que tenías, así que conviene dejarlo claro desde el principio.

La vía oficial de Meta para automatizar WhatsApp es la **WhatsApp Cloud API**, y
funciona así: das de alta el número en Meta y **ese número deja de poder usarse en
la app de WhatsApp o WhatsApp Business**. Los mensajes ya no pasan por ningún
teléfono; llegan a un servidor por webhook. Es decir:

- **El bot vive en un servidor, no en el iPad.** No hace falta que el iPad esté
  encendido, ni con cobertura, ni con la app abierta.
- **La SIM sólo se usa una vez**, para recibir el SMS o la llamada de verificación
  al dar el número de alta. Después puedes guardarla en un cajón.
- **El iPad sigue siendo útil**, pero como *pantalla*: tus comerciales abren el
  dashboard y desde ahí leen las conversaciones y contestan a mano cuando la IA
  escala (endpoints `/api/conversations/...` más abajo).

La alternativa —enganchar una librería no oficial a la sesión real de WhatsApp del
iPad— sí funciona técnicamente, pero incumple los términos de WhatsApp y el
riesgo habitual es perder el número. Para el número por el que entra tu negocio,
no compensa.

> Si el número que quieres usar ya tiene WhatsApp normal instalado, tendrás que
> borrar esa cuenta antes de darlo de alta en la Cloud API. Y si el número ya
> tiene historial con clientes, valora usar uno nuevo: el alta se lleva por
> delante las conversaciones existentes.

---

## Cómo funciona

```
Cliente en WhatsApp
      │
      ▼
WhatsApp Cloud API (Meta)  ──webhook──▶  Este servicio
                                            │
                          ┌─────────────────┼──────────────────┐
                          ▼                 ▼                  ▼
                    Claude (Opus 5)   Shopify Admin API   Tu dashboard
                    decide y redacta   catálogo real      leads + traspasos
```

Detalles que importan en el día a día:

- **Agrupa mensajes.** La gente escribe "hola", "una pregunta", "por el Audi" en
  tres mensajes seguidos. El servicio espera unos segundos de silencio
  (`DEBOUNCE_MS`) y contesta una sola vez a todo.
- **No se inventa nada.** Cualquier dato de un producto sale de Shopify vía la
  herramienta `buscar_catalogo`. Si no está en el catálogo, escala.
- **Entiende fotos.** Quien vende su coche manda seis fotos antes que una
  descripción, así que las imágenes se procesan. Los audios todavía no: el
  asistente lo dice y pide que se lo escriban.
- **No pisa a los comerciales.** Cuando una conversación pasa a modo `human`, la
  IA se calla hasta que la devuelves a modo `bot` desde el dashboard.
- **No pierde leads.** Todo se guarda primero en SQLite y luego se envía al
  dashboard, con reintentos si tu endpoint está caído.

### Cuándo escala a un humano

Automáticamente, en cuanto el cliente: hace una oferta o regatea · pide
financiación o permuta · quiere reservar, dar una señal o pagar · pide una
tasación en firme · pregunta por temas legales, transferencias o cargas · se
queja · pide hablar con una persona · o pregunta algo que no está en el catálogo.

Al escalar se avisa por WhatsApp al número de `HANDOFF_NOTIFY_NUMBER` con un
resumen del caso.

---

## Puesta en marcha

### 1. Meta / WhatsApp Cloud API

1. Crea una app de tipo *Business* en [developers.facebook.com](https://developers.facebook.com)
   y añádele el producto **WhatsApp**.
2. Verifica la empresa en Meta Business Manager. **Esto es lo que más tarda**
   (suele ir de un par de días a una semana) y hace falta CIF, dirección y algún
   justificante. Empieza por aquí.
3. Da de alta el número de teléfono y verifícalo con la SIM.
4. Crea un **usuario de sistema** con un token permanente y permisos
   `whatsapp_business_messaging` y `whatsapp_business_management`. El token que
   te da la consola por defecto caduca a las 24 horas y no sirve.
5. Copia el *App Secret* (Configuración → Básica) y el *Phone Number ID*.

### 2. Shopify

Crea una app privada en tu tienda con el permiso **`read_products`** y copia el
token de Admin API.

### 3. El servicio

```bash
cp .env.example .env   # y rellena los valores
npm install
npm run dev
```

### 4. Conectar el webhook

El webhook tiene que ser **HTTPS y público**. En local, con
[ngrok](https://ngrok.com): `ngrok http 3000`.

En Meta → WhatsApp → Configuración, pon:

- **URL de devolución de llamada**: `https://tu-dominio/webhook/whatsapp`
- **Token de verificación**: el mismo valor que pusiste en `WHATSAPP_VERIFY_TOKEN`
- **Suscríbete al campo `messages`** (si no, no llega nada)

---

## Conectar tu dashboard

Hay dos modos y puedes usar los dos a la vez.

### Modo PUSH — el servicio avisa a tu dashboard

Pon la URL en `CRM_WEBHOOK_URL` y cada lead llega como `POST` con este JSON:

```json
{
  "origen": "whatsapp",
  "lead_id": 42,
  "telefono": "34600111222",
  "nombre": "Marta",
  "email": null,
  "intencion": "vender",
  "categoria": "coche",
  "creado_en": "2026-08-22T10:31:00.000Z",
  "presupuesto": "pide 12.000€",
  "ubicacion": "Málaga",
  "articulo": {
    "marca": "Audi",
    "modelo": "A4 Avant",
    "anio": 2018,
    "kilometros": 96000,
    "combustible": "diésel",
    "estado": "buen estado, ruedas nuevas",
    "precio_deseado": "12.000€",
    "tiene_fotos": true
  },
  "notas": "Quiere venderlo esta semana, se muda fuera."
}
```

Si respondes con `{"id": "..."}` se guarda como referencia cruzada. Cualquier
respuesta que no sea 2xx hace que el lead se reintente durante un rato.

Si tu dashboard espera otros nombres de campo, se mapean en un único sitio:
`toCrmPayload()` en `src/crm/index.ts`.

### Modo PULL — tu dashboard consulta cuando quiere

Pon un `API_TOKEN` y llama con `Authorization: Bearer <token>`:

| Método | Ruta | Para qué |
|---|---|---|
| `GET` | `/api/leads?limit=50&offset=0` | Leads más recientes |
| `GET` | `/api/conversations` | Conversaciones y su estado (`bot` / `human`) |
| `GET` | `/api/conversations/:waId/messages` | Historial de una conversación |
| `POST` | `/api/conversations/:waId/status` | `{"status":"bot"}` devuelve el control a la IA |
| `POST` | `/api/conversations/:waId/send` | `{"text":"..."}` contesta a mano por el mismo número |

Los dos últimos son los que convierten el iPad en un puesto de trabajo útil.

---

## Despliegue

Cualquier sitio que aguante un proceso Node con disco persistente sirve: Railway,
Fly.io, Render, un VPS con Docker. Lo único que **no** vale es un entorno
serverless sin disco, porque la base de datos SQLite (`DB_PATH`) tiene que
sobrevivir a los reinicios.

```bash
npm run build && npm start
```

Cuando el volumen crezca, migrar de SQLite a Postgres es cambiar `src/db.ts` y
nada más: el resto del código no sabe qué base de datos hay debajo.

---

## Costes aproximados

- **Cloud API de Meta**: no tiene cuota fija. Desde julio de 2025 se paga por
  mensaje de plantilla enviado, según categoría y país. Los mensajes de servicio
  dentro de la ventana de atención al cliente de 24 horas —que es donde va a
  estar casi todo tu tráfico, porque siempre escribe primero el cliente— han sido
  gratuitos, pero **Meta ha anunciado que dejan de serlo el 1 de octubre de
  2026**. Confirma la tarifa vigente para España antes de hacer números.
- **Claude**: se paga por token. El prompt de sistema y las herramientas van
  cacheados, así que a partir de la segunda conversación el coste por respuesta
  baja bastante.
- **Servidor**: unos pocos euros al mes.

---

## Lo que aún no hace

- **Transcribir audios.** En España la mitad de los clientes mandan notas de voz.
  El asistente hoy pide que se lo escriban; añadir transcripción es el siguiente
  paso natural y probablemente el que más se nota.
- **Publicar automáticamente en Shopify** lo que compramos a un particular.
- **Plantillas de mensaje** para escribir tú primero a un cliente pasadas las 24
  horas (hay que darlas de alta y que Meta las apruebe).
- **Panel propio.** A propósito: la idea es que se enganche al dashboard que ya
  tenéis.

---

## Estructura

```
src/
├── index.ts              arranque del servidor
├── config.ts             variables de entorno validadas
├── db.ts                 SQLite: conversaciones, mensajes, leads
├── pipeline.ts           agrupado de mensajes y envío de respuestas
├── api.ts                API para el dashboard
├── agent/
│   ├── index.ts          bucle de herramientas contra Claude
│   ├── prompt.ts         personalidad y reglas del asistente
│   └── tools.ts          catálogo, leads y traspaso a humano
├── catalog/shopify.ts    búsqueda de productos
├── crm/index.ts          envío de leads al dashboard con reintentos
└── whatsapp/
    ├── webhook.ts        recepción y parseo de mensajes
    ├── client.ts         envío de mensajes y descarga de adjuntos
    └── signature.ts      verificación de la firma de Meta
```
