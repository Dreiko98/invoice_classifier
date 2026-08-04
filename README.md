# Administración y clasificación automática de facturas

Aplicación autónoma para consultar varios buzones IMAP, detectar facturas, extraer datos
con OpenAI, asignarlas a comunidades y archivarlas. Incluye dos procesos independientes:

- `web`: panel administrativo en español servido por Gunicorn para configuración,
  revisión e historial.
- `worker`: bot de correo en segundo plano.

El flujo anterior sigue disponible: IMAP genérico, varios buzones independientes,
`UIDVALIDITY` + UID, SHA-256 global, extracción estructurada, clasificación fuzzy,
renombrado sin sobrescritura y SQLite.

## Arquitectura

```text
Navegador -> Flask web -----------+
                                  +-> state/processing.sqlite3 (WAL)
IONOS -> worker IMAP -> OpenAI ---+-> data/comunidades/...
                                  +-> data/unclassified/...
```

Los buzones, comunidades, proveedores, aliases, servicios, almacenamiento, ejecuciones,
revisiones y auditoría viven en SQLite. Las contraseñas IMAP se cifran con Fernet. La
clave maestra y la clave OpenAI permanecen exclusivamente en el entorno.

## Requisitos

- Docker Engine con Compose v2, recomendado; o Python 3.12.
- Acceso IMAP saliente y acceso HTTPS a la API de OpenAI.
- Una clave de API de OpenAI.
- En IONOS: servidor `imap.ionos.es`, puerto `993`, SSL/TLS y usuario igual al correo.

## Primera puesta en marcha con Docker

1. Crea la configuración local:

   ```bash
   cp .env.example .env
   docker build -t invoice-classifier:bootstrap .
   docker run --rm invoice-classifier:bootstrap python manage.py generate-master-key
   ```

2. Copia el resultado en `APP_MASTER_KEY` y define también:

   ```dotenv
   APP_SECRET_KEY=una-cadena-aleatoria-diferente-de-32-o-mas-caracteres
   INITIAL_ADMIN_USERNAME=admin
   INITIAL_ADMIN_PASSWORD=una-contraseña-larga-y-unica
   OPENAI_API_KEY=tu-clave-real
   ```

   `APP_MASTER_KEY` no debe cambiarse sin recifrar los secretos. Si se pierde, no será
   posible recuperar las contraseñas IMAP guardadas. `.env` está ignorado por Git.

3. Prepara el volumen para el usuario no privilegiado del contenedor:

   ```bash
   mkdir -p data state
   sudo chown -R 10001:10001 data state
   ```

4. Construye y arranca:

   ```bash
   docker compose up -d --build
   docker compose ps
   docker compose logs -f web worker
   ```

5. Abre `http://localhost:8080`, inicia sesión y cambia/elimina
   `INITIAL_ADMIN_PASSWORD` del `.env` después de confirmar que el administrador existe.
   También puede crearse de forma interactiva:

   ```bash
   docker compose run --rm web python manage.py create-admin --username admin
   ```

Para HTTPS detrás de un proxy inverso, configura `COOKIE_SECURE=true`.

## Migración desde la configuración anterior

Los buzones `MAILBOX_N_*` siguen admitidos como transición. Para importarlos en SQLite
cifrando sus contraseñas:

```bash
docker compose run --rm web python manage.py import-mailboxes-from-env
```

El comando no imprime secretos. Después de verificar los buzones desde el panel se
pueden retirar las variables `MAILBOX_N_*`. El worker prefiere siempre los buzones
activos de SQLite y solo usa `.env` cuando la tabla está vacía.

Las comunidades del CSV heredado se importan automáticamente una sola vez si la tabla
está vacía. También existe el comando explícito:

```bash
docker compose run --rm web python manage.py import-communities \
  --csv /app/assets/comunidades.csv
```

Los nombres de proveedores presentes en el histórico se migran como registros marcados
para revisión administrativa. En una instalación nueva, un proveedor que no figure en
el maestro enviará la factura a revisión; el bot no crea proveedores inventados.

Las migraciones SQLite son versionadas, idempotentes y se aplican al iniciar. Antes de
actualizar en producción:

```bash
docker compose stop worker web
cp state/processing.sqlite3 state/processing.sqlite3.backup
docker compose up -d --build
```

Las instalaciones nuevas usan `state/` para SQLite y `data/` para documentos. Si la
instalación anterior conserva `SQLITE_PATH=/app/data/processing.sqlite3`, no cambies esa
ruta hasta copiar la base con los servicios detenidos y verificar el backup.

No se mueve el histórico automáticamente. Para revisar la nueva organización temporal:

```bash
docker compose run --rm web python manage.py migrate-files
docker compose run --rm web python manage.py migrate-files --run
```

El primer comando es siempre un `dry-run`.

## Uso del panel

El panel está pensado para personal administrativo sin conocimientos técnicos. El inicio
indica **Todo está al día** durante el funcionamiento normal y solo muestra un aviso
cuando una factura ya analizada necesita una decisión humana. La espera hasta el próximo
ciclo de polling no se presenta como una tarea pendiente.

Secciones:

- **Comunidades**: alta, edición, baja lógica, búsqueda, datos administrativos, alias,
  direcciones alternativas, CUPS, contratos y referencias exactas.
- **Proveedores**: datos, servicio principal, alias, marcas, dominios y CIF alternativos.
- **Correos**: alta simplificada de cuentas IONOS y prueba de conexión; servidor, puerto,
  SSL, usuario e INBOX se completan automáticamente y la contraseña se cifra.
- **Carpeta de destino**: elección de la raíz permitida y prueba de escritura.
- **Revisar**: aparece en el menú únicamente cuando existen facturas ambiguas, no
  clasificadas o con error que requieren intervención.

Las rutas técnicas de buzones, servicios, ejecuciones e historial se conservan para
soporte y administración, pero no aparecen en la navegación cotidiana.

Archivar una comunidad, proveedor o buzón conserva el histórico. Los formularios usan
CSRF, las cookies son `HttpOnly`/`SameSite=Lax` y los intentos de login se limitan.

## Funcionamiento del worker

El worker recupera los mensajes mediante `BODY.PEEK[]`, por lo que leerlos para analizar
no añade `\Seen`. Considera remitente, `Reply-To`, destinatario, asunto, cuerpo plano o
HTML saneado, nombres y contenido de adjuntos.

Admite PDF, JPG/JPEG, PNG, TIFF y WEBP. Las imágenes se envían al modelo visual. Si una
factura está en el cuerpo, genera un PDF auditable con cabeceras y texto saneado. Se
limita el contexto enviado al modelo.

Política:

- `not_invoice`: huella mínima; no se marca ni mueve el correo.
- `needs_review`: no se marca como leído; se mueve a `Facturas/Pendientes de revisión`
  cuando procede y aparece en el panel.
- todos los documentos clasificados en una comunidad: se archivan, se marca el mensaje
  y se mueve a la carpeta estable de esa comunidad.
- varias comunidades o algún documento incierto: los archivos válidos se conservan y
  el mensaje va a revisión.
- error confirmado en una factura: se registra y se intenta mover a errores.

El movimiento usa `MOVE` si existe; en caso contrario copia, verifica la respuesta,
marca el original como eliminado y ejecuta `EXPUNGE`. El delimitador se obtiene mediante
`LIST`. Un fallo IMAP posterior no revierte un PDF ya archivado.

Sincronización manual de carpetas:

```bash
docker compose run --rm web python manage.py sync-imap-folders
```

## Clasificación e idempotencia

OpenAI solo extrae texto estructurado; nunca decide IDs internos. La aplicación resuelve
comunidades y proveedores existentes con prioridad para coincidencias exactas (CUPS,
contrato, referencia y CIF), seguidas de alias y dirección fuzzy. Guarda explicación,
campos coincidentes y versiones de extractor/prompt/clasificador.

Controles de duplicados:

- mensaje: buzón + `UIDVALIDITY` + UID;
- documento: SHA-256 global, aunque se reenvíe o cambie de nombre;
- versiones y cola explícita permiten reprocesar sin perder el resultado anterior.

Las colisiones reciben `_02`, `_03`, etc.; nunca se sobrescribe un archivo.

## Rutas de archivos

Estructura predeterminada:

```text
data/comunidades/<comunidad>/<AAAA>/<MM>/<AAAA-MM>_<servicio>_<proveedor>.pdf
data/unclassified/<nombre-original-seguro>.pdf
data/incoming/...
state/processing.sqlite3
```

Opciones: comunidad/año/mes, comunidad/año, año/mes/comunidad o sin subdivisión.
`ALLOWED_STORAGE_ROOTS` es una lista separada por `:` en Linux. La aplicación resuelve
rutas reales y rechaza escapes `../` y descargas fuera de esas raíces.

Si el servicio está alojado externamente, monte aquí almacenamiento del servidor o un
NAS mediante NFS/SMB. Un servidor remoto no puede modificar directamente una carpeta de
un PC que esté apagado o no sea accesible.

## CLI del worker

Compatibilidad anterior:

```bash
python main.py
python main.py --once
python main.py --dry-run
python main.py --dry-run --mailbox cuenta@dominio.com --max-emails 10
```

`--dry-run` conecta y lista lo que procesaría, sin escribir documentos/SQLite, marcar ni
mover correos y sin llamar a OpenAI.

Prueba de un buzón dinámico:

```bash
docker compose run --rm web python manage.py test-mailbox cuenta@dominio.com
```

La misma operación por ID y la entrada modular equivalente son:

```bash
docker compose run --rm web python -m invoice_classifier.cli test-mailbox --mailbox-id 1
```

## Desarrollo y pruebas

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -q
```

Validación sintética heredada:

```bash
python validate.py --expected assets/esperado.csv --database state/processing.sqlite3
```

Healthchecks:

```bash
curl http://localhost:8080/health
docker compose ps
```

Los logs se emiten a stdout/stderr y Docker los rota (`10 MB`, tres ficheros). Nunca se
registran claves, contraseñas ni secretos.

## Añadir un nuevo buzón

Desde **Buzones → Añadir**, indica nombre, correo, servidor, puerto, SSL, usuario,
contraseña y carpeta. Guarda y pulsa **Probar**. El siguiente ciclo lo utilizará sin
editar `.env`, código ni Docker. Un fallo en ese buzón se registra de forma independiente
y no interrumpe los demás.

## Seguridad operativa

- Use HTTPS, `COOKIE_SECURE=true` y un proxy inverso en producción.
- Restrinja permisos de `.env` (`chmod 600 .env`) y haga copias cifradas de SQLite.
- Rote cualquier secreto compartido por chat o presente en una plantilla antigua.
- No exponga el puerto web directamente a Internet sin firewall/proxy/autenticación.
- Conserve `APP_MASTER_KEY` en el gestor de secretos del proveedor.

### Restauración y rotación

Para restaurar, detén ambos servicios, conserva una copia del estado actual, reemplaza
`processing.sqlite3` por el backup junto con sus PDF correspondientes y vuelve a
arrancar. No copies solamente SQLite si las rutas de documentos han cambiado.

La primera versión no recifra automáticamente todas las contraseñas al cambiar
`APP_MASTER_KEY`. Para rotarla de forma segura, conserva la clave anterior, vuelve a
guardar cada contraseña desde **Buzones** usando la clave nueva y comprueba las
conexiones antes de retirar la anterior. Rotar `APP_SECRET_KEY` cierra todas las sesiones
de navegador, pero no afecta a IMAP.

### Errores habituales

- **Permiso denegado**: revisa que `data/` y `state/` pertenezcan al UID/GID `10001`.
- **El panel no arranca**: valida longitud/formato de `APP_SECRET_KEY` y
  `APP_MASTER_KEY`, y consulta `docker compose logs web`.
- **Un buzón falla**: usa el botón **Probar** o `test-mailbox`; los demás continúan.
- **No se mueve el correo**: la factura local permanece archivada y la incidencia se
  muestra en historial; revisa permisos y nombres de carpetas IMAP.
- **Documento en revisión**: completa proveedor/comunidad o añade CUPS/contrato/alias
  para mejorar futuras decisiones deterministas.

### Límites conocidos de SQLite

SQLite debe permanecer en disco local: no sitúes `state/` en NFS, Samba, Dropbox ni una
carpeta sincronizada. WAL, `busy_timeout` y leases cubren esta primera versión de un solo
servidor. Para alta disponibilidad, varios hosts o mayor concurrencia, la evolución
prevista es PostgreSQL y una cola de tareas; los repositorios separan SQL de las rutas
web/worker para facilitar esa migración.
