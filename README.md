# Chatbot de WhatsApp de Sidonia

Atiende WhatsApp resolviendo dos cosas:

- **Dudas de quien quiere vender** su coche, barco o casa con Sidonia: cómo
  funciona el proceso, comisiones, plazos, papeleo.
- **Consultas de quien quiere comprar**: qué hay en cartera ahora mismo, con
  precios y características leídos en vivo del catálogo.

Cuando no sabe algo, o el cliente quiere negociar, reservar o pagar, avisa a una
persona del equipo por WhatsApp y se calla para no pisarla.

## Cómo está montado

```
WhatsApp  ──►  Cloud Run (este servicio)  ──►  Claude (Anthropic)
                      │
                      ├──► knowledge/*.md      cómo funciona Sidonia
                      ├──► catálogo            dashboard o JSON local
                      └──► Firestore           historial de conversación
```

El bot **no inventa**. Sólo afirma lo que está en `knowledge/` o lo que devuelve
el catálogo. Todo lo demás lo deriva a una persona.

| Fichero | Qué hace |
|---|---|
| `app/main.py` | Webhook de Meta: verifica firma, deduplica, responde 200 y trabaja en segundo plano |
| `app/agent.py` | Prompt del sistema, herramientas y bucle de conversación con Claude |
| `app/whatsapp.py` | Cliente de la Cloud API y parseo de webhooks |
| `app/catalog.py` | Catálogo: dashboard por HTTP o `data/catalog.json` |
| `app/conversations.py` | Historial por número (memoria o Firestore) |
| `app/knowledge.py` | Carga los `.md` de `knowledge/` |
| `knowledge/*.md` | **Lo que el bot sabe.** Se edita sin tocar código |

---

## ⚠️ Antes de dar el número a un cliente real

Las plantillas de `knowledge/` vienen **sin rellenar**: todo lo que está entre
`<<` y `>>` es un hueco. Mientras siga así, el bot dirá "eso lo confirma un
compañero" en lugar de responder — que es lo correcto, pero no sirve de mucho.

Rellenad por orden de importancia:

1. `knowledge/02-como-vendemos-tu-producto.md` — **la comisión y los plazos**.
   Es lo que más van a preguntar.
2. `knowledge/01-sidonia.md` — teléfono, dirección, horario.
3. `knowledge/03-comprar-en-sidonia.md` — garantías, reservas, financiación.

Para ver cuántos huecos quedan:

```bash
curl https://TU-SERVICIO.run.app/health
# → {"huecos_sin_rellenar": 47, ...}
```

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
   `whatsapp_business_management`. El token que sale en la pantalla de API Setup
   caduca en 24 h y no vale para producción.
5. Copia la **clave secreta de la aplicación** (*Configuración → Básica*).

### 2. Secretos en Google Cloud

```bash
PROJECT_ID=tu-proyecto

for s in whatsapp-verify-token whatsapp-access-token whatsapp-app-secret anthropic-api-key; do
  gcloud secrets create "$s" --project "$PROJECT_ID" --replication-policy=automatic
done

# Y para cada uno:
printf '%s' 'VALOR' | gcloud secrets versions add whatsapp-access-token \
  --project "$PROJECT_ID" --data-file=-
```

`whatsapp-verify-token` es una cadena que eliges tú; sólo la usa Meta para
verificar el webhook al darlo de alta.

Da acceso a la cuenta de servicio de Cloud Run:

```bash
NUM=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')
for s in whatsapp-verify-token whatsapp-access-token whatsapp-app-secret anthropic-api-key; do
  gcloud secrets add-iam-policy-binding "$s" --project "$PROJECT_ID" \
    --member="serviceAccount:${NUM}-compute@developer.gserviceaccount.com" \
    --role=roles/secretmanager.secretAccessor
done
```

### 3. Desplegar

```bash
export PROJECT_ID=tu-proyecto
export WHATSAPP_PHONE_NUMBER_ID=123456789012345
export HANDOFF_NUMBERS=34600111222,34600333444   # sin '+'
./scripts/deploy.sh
```

### 4. Conectar el webhook

En *WhatsApp → Configuration → Webhook*:

- **Callback URL**: `https://TU-SERVICIO.run.app/webhook`
- **Verify token**: el valor de `whatsapp-verify-token`
- Suscríbete al campo **`messages`** (si no lo marcas, no llega nada).

Meta llama al endpoint `GET /webhook` para verificar. Si falla, mira los logs:

```bash
gcloud run services logs read sidonia-whatsapp-bot --region europe-southwest1 --limit 50
```

---

## Conectar el catálogo al dashboard

Mientras no haya endpoint, el bot lee `data/catalog.json`:

```bash
cp data/catalog.example.json data/catalog.json   # y edítalo
```

Cuando el dashboard exponga el catálogo, basta con definir `CATALOG_API_URL`
(y `CATALOG_API_TOKEN` si va protegido). El endpoint debe devolver una lista de
objetos JSON, o `{"items": [...]}`. Campos que se usan:

| Campo | Alias aceptados | Obligatorio |
|---|---|---|
| `ref` | `id`, `reference`, `referencia` | recomendado |
| `category` | `tipo`, `type` — coche / barco / casa | sí |
| `title` | `titulo`, `nombre`, `name` | sí |
| `price` | `precio` | recomendado |
| `location` | `ubicacion`, `localidad`, `ciudad` | no |
| `year` | `anio`, `año` | no |
| `status` | `estado` — `vendido`/`retirado` se ocultan | no |
| `url` | `link`, `enlace` | recomendado |

Cualquier otro campo (`kilometros`, `eslora`, `habitaciones`…) se pasa al modelo
tal cual, así que no hace falta tocar código para añadir datos nuevos.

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

Con `DRY_RUN=true` el bot no envía nada a WhatsApp: escribe en el log lo que
habría mandado. Útil para probar el prompt sin gastar mensajes.

Para que Meta llegue a tu máquina, expón el puerto con un túnel
(`cloudflared tunnel --url http://localhost:8080` o ngrok) y pon esa URL como
callback en una app de pruebas.

### Tests

```bash
pytest
```

Cubren la lógica pura: verificación de firma, parseo de webhooks, troceo de
mensajes, filtros del catálogo y recorte del historial.

---

## Cosas que conviene saber

**Ventana de 24 h.** WhatsApp sólo deja escribir texto libre en las 24 h
siguientes al último mensaje del cliente. El bot siempre responde dentro de esa
ventana, así que no le afecta. Sí afecta al aviso al equipo: si el comercial no
ha escrito al bot en 24 h, el aviso falla. Por eso existe
`HANDOFF_TEMPLATE_NAME` — crea una plantilla de utilidad en Meta y pon su
nombre ahí.

**Coste.** Se paga por dos lados: las conversaciones a Meta (tarifa de servicio
en España) y los tokens a Anthropic. El prompt del sistema va con caché, así que
a partir del segundo mensaje el conocimiento cuesta ~10 % de lo que costaría sin
ella. El modelo se cambia con `CLAUDE_MODEL` sin tocar código; `claude-sonnet-5`
sale más barato que el `claude-opus-5` que viene por defecto, a cambio de algo
menos de finura en las respuestas.

**Escalado.** Con `CONVERSATION_BACKEND=memory` y más de una instancia, cada
instancia tendría un historial distinto y el bot parecería desmemoriado. En
Cloud Run usa `firestore` (es lo que hace `deploy.sh`).

**Audios y fotos.** No se procesan: el bot pide que se lo escriban. Transcribir
notas de voz es un añadido razonable más adelante — la gente manda muchas.

**Privacidad.** El historial se guarda 24 h y se borra solo. El bot tiene
instrucción de no pedir ni repetir DNI, cuentas bancarias ni tarjetas.
