# Clasificador multibuzón de facturas

Servicio Python que consulta uno o más buzones por IMAP, extrae adjuntos PDF, obtiene
datos estructurados con OpenAI, asigna cada factura a una comunidad por similitud de
dirección y conserva una auditoría completa en SQLite.

No contiene dependencias específicas de Gmail. Para la demo se configura IONOS mediante
`imap.ionos.es:993` con SSL/TLS.

## Instalación

Con Python 3.12:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
pytest
```

Con Docker:

```bash
docker compose up -d --build
docker compose logs -f invoice-classifier
```

## Configuración

Copia la plantilla, que no contiene secretos:

```bash
cp .env.example .env
```

Configuración mínima para IONOS:

```dotenv
IMAP_HOST=imap.ionos.es
IMAP_PORT=993
IMAP_USE_SSL=true
IMAP_FOLDER=INBOX

MAILBOX_1_EMAIL=salvest1@germanmallo.com
MAILBOX_1_PASSWORD=clave-real-del-primer-buzon
MAILBOX_2_EMAIL=salvest2@germanmallo.com
MAILBOX_2_PASSWORD=clave-real-del-segundo-buzon
MAILBOX_3_EMAIL=salvest3@germanmallo.com
MAILBOX_3_PASSWORD=clave-real-del-tercer-buzon

OPENAI_API_KEY=sk-clave-real
OPENAI_MODEL=gpt-5.6-luna
```

`.env` figura en `.gitignore`. No deben copiarse contraseñas a código, tests, imágenes
Docker ni logs.

Si una contraseña contiene `#`, espacios u otros caracteres especiales, escríbela entre
comillas simples en `.env`, por ejemplo `MAILBOX_1_PASSWORD='valor-especial'`.

### Añadir otro buzón

Añade el siguiente índice disponible; no es necesario modificar Python:

```dotenv
MAILBOX_4_EMAIL=nuevo-buzon@germanmallo.com
MAILBOX_4_PASSWORD=clave-real
```

Los índices pueden tener huecos. Cada buzón abre y cierra su propia conexión. Un fallo
de una cuenta queda registrado en logs y no impide consultar las demás.

## Ejecución

El punto de entrada solicitado está disponible en la raíz:

```bash
python main.py
```

El proceso ejecuta ciclos con la frecuencia de `POLL_INTERVAL_SECONDS`. Para ejecutar
una sola consulta:

```bash
python main.py --once
```

Limitar por buzón o número de mensajes por buzón y ciclo:

```bash
python main.py --mailbox salvest1@germanmallo.com
python main.py --max-emails 10
python main.py --mailbox salvest1@germanmallo.com --max-emails 10 --once
```

### Dry-run

```bash
python main.py --dry-run
python main.py --dry-run --mailbox salvest1@germanmallo.com --max-emails 10
```

Este modo conecta y lista UID, asunto, adjuntos, SHA-256 y condición de duplicado. No
llama a OpenAI, no añade registros de mensajes o adjuntos, no archiva PDF, no marca
mensajes como leídos y no mueve correos. Puede crear el fichero SQLite vacío para
consultar el estado de duplicados.

## Flujo de correo

El sistema busca por `UID ALL`, no por `UNSEEN`; por eso procesa también mensajes que
un usuario haya abierto. `UIDVALIDITY` y UID se leen del servidor.

Para cada PDF:

1. Conserva el nombre original como metadato.
2. Calcula SHA-256.
3. Registra `downloaded` y después `processing`.
4. Evita la llamada a OpenAI si el hash ya terminó anteriormente.
5. Registra `classified`, `unclassified`, `duplicate` o `error`.

Al completar todos los PDF, marca el mensaje como leído e intenta moverlo a
`Procesados`, creando la carpeta si hace falta. Si falla solamente el movimiento, la
clasificación sigue siendo correcta y la incidencia queda registrada. Si falla un PDF,
registra el error e intenta mover el mensaje original a `Errores`.

Los mensajes sin PDF quedan registrados como `ignored` en `processed_messages`, sin
generar una excepción ni modificar su estado IMAP.

## Idempotencia

SQLite usa dos controles complementarios:

- Identidad del adjunto: buzón + `UIDVALIDITY` + UID + SHA-256.
- Hash SHA-256 global: evita reprocesar el mismo PDF si se reenvía, cambia de nombre o
  llega a otro buzón.

La restricción principal es:

```text
UNIQUE(mailbox, uidvalidity, message_uid, attachment_sha256)
```

## Archivos y base de datos

```text
data/comunidades/<comunidad-normalizada>/AAAA-MM_tipo_proveedor.pdf
data/unclassified/<nombre-original-normalizado>.pdf
data/processing.sqlite3
```

Las colisiones reciben sufijos deterministas `_02`, `_03`, etc.; nunca se sobrescribe
un PDF existente.

Tablas SQLite:

- `processed_messages`: estado global de cada mensaje IMAP.
- `processed_attachments`: metadatos de correo, factura, clasificación, destino, estado
  y errores de cada PDF.

Estados de adjuntos: `downloaded`, `processing`, `classified`, `unclassified`,
`duplicate` y `error`.

## Validación sintética

```bash
python validate.py --expected assets/esperado.csv --database data/processing.sqlite3
```

En Docker:

```bash
docker compose exec invoice-classifier python validate.py \
  --expected /app/assets/esperado.csv --database /app/data/processing.sqlite3
```

## Reintentos y logs

`IMAP_MAX_RETRIES` controla los intentos de conexión y `IMAP_RETRY_DELAY_SECONDS` la
espera incremental. No se registran contraseñas ni claves. Los logs usan campos
legibles como `mailbox`, `uid`, `status`, `attachment`, `output` y `confidence`.
Se escriben en stdout/stderr: con Docker se consultan mediante
`docker compose logs -f invoice-classifier`; no se crea un fichero de log separado.
