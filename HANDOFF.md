# Handoff técnico — aplicación administrativa de facturas

Actualizado: 2026-08-04 (Europe/Madrid)

## Estado

Se ha evolucionado el clasificador multibuzón existente a una primera versión funcional
con dos componentes independientes:

- `web`: Flask + plantillas en español, servido por Gunicorn.
- `worker`: proceso IMAP/OpenAI continuo conservando CLI y pipeline anterior.

La imagen construida localmente es `invoice-classifier:latest`. El contenedor operativo
antiguo `invoice-classifier-local` no se ha sustituido ni reiniciado durante el trabajo.
Antes de desplegar la nueva versión hay que añadir las claves web al `.env`, preparar
permisos de `data/` y `state/`, importar buzones y hacer backup.

Existe además una previsualización web efímera en `http://localhost:8081`, contenedor
`invoice-admin-preview`. No tiene worker, no consulta IMAP/OpenAI y usa base y carpetas
temporales (`tmpfs`); su contenido desaparece al retirar el contenedor. GreenMail sigue
ocupando el puerto 8080. No copiar credenciales temporales de la preview a producción.

## Funcionalidad implementada

- Login, logout, scrypt, sesiones opacas SQLite, cookies HttpOnly/SameSite, CSRF también
  en login, rate limiting y cabeceras HTTP de seguridad.
- Interfaz cotidiana simplificada para una persona no técnica. El menú visible contiene
  Inicio, Comunidades, Proveedores, Correos, Carpeta de destino y Salir. **Revisar**
  aparece solo cuando existe una excepción que requiere una decisión humana.
- El inicio muestra “Todo está al día” durante el funcionamiento normal. El intervalo de
  polling (90 segundos por defecto) es invisible y no se presenta como trabajo pendiente.
- Las vistas técnicas de buzones, servicios, historial y ejecuciones siguen implementadas
  y accesibles por URL para soporte, pero se retiraron de la navegación ordinaria.
- **Correos** presenta un formulario IONOS simplificado: nombre, dirección, contraseña y
  activación. Completa internamente `imap.ionos.es`, puerto 993, SSL/TLS, usuario igual a
  la dirección e `INBOX`; permite probar la conexión sin mostrar de nuevo la contraseña.
- El botón de ejecución manual se retiró del dashboard. La cola SQLite permanece
  disponible internamente y el web continúa sin ejecutar el worker directamente.
- CRUD/baja lógica y búsqueda de comunidades, proveedores y buzones.
- Alias, CUPS, contratos, referencias, CIF, dominios y servicios ampliables.
- Contraseñas IMAP cifradas con Fernet y `APP_MASTER_KEY` externa.
- Prueba de conexión IMAP desde web y CLI.
- Configuración visible de almacenamiento reducida a carpeta principal y prueba de
  escritura. Los layouts, subdirectorios y patrón seguro se conservan como valores
  internos. La raíz continúa restringida a `ALLOWED_STORAGE_ROOTS`.
- Historial filtrable, detalle de extracción/decisión, descarga y previsualización con
  control de acceso y validación de ruta.
- Pantalla de excepciones con lenguaje administrativo sencillo; no muestra los correos
  normales descartados. Revisión manual, corrección y archivado, decisión manual separada, conservación del
  resultado automático, auditoría, alias opt-in, no-factura y reprocesado persistente.
- Contexto de correo: remitente, Reply-To, destinatario, asunto, texto, HTML saneado y
  relación/nombres de adjuntos, con límites.
- PDF, JPG/JPEG, PNG, TIFF y WEBP; TIFF se normaliza solo para el modelo y se conserva el
  original. Facturas en cuerpo se representan como PDF auditable.
- Preclasificación `invoice_candidate`, `needs_review` y `not_invoice`; usa
  `BODY.PEEK[]`. Los correos claramente ajenos no se marcan, mueven ni archivan. Los
  dudosos reales aparecen como excepción, no como espera de procesamiento.
- Clasificación determinista en SQLite: identificadores exactos primero, luego aliases y
  fuzzy. OpenAI no devuelve IDs internos.
- Proveedor y servicio deben existir/admitirse; de lo contrario se revisan.
- Política multidocumento y carpetas IMAP `Facturas/<comunidad>`, `Sin clasificar`,
  `Pendientes de revisión` y `Errores`, con delimitador obtenido por `LIST`. Si todos los
  documentos pertenecen a la misma comunidad, el correo se marca como leído y se mueve
  a su carpeta estable. Si contiene varias comunidades, los PDF se archivan por separado
  y el correo se deriva a revisión porque un mensaje IMAP no puede residir en varias
  carpetas de destino a la vez.
- SHA-256 para PDF, imagen y cuerpo; UID/UIDVALIDITY; reproceso manual o por cambio de
  versión controlado.
- Lease SQLite evita dos ciclos y bloquea una corrección mientras procesa el worker.
- WAL, `busy_timeout`, migraciones multiproceso serializadas por lock local.
- Servicios Docker web/worker, healthchecks, UID 10001, límites, `no-new-privileges` y
  rotación de logs.
- Salida en `data/`; estado nuevo en `state/`. Una instalación antigua puede conservar
  temporalmente SQLite en `data/` mediante su `SQLITE_PATH` actual.

## Migraciones

```text
0001_admin_schema
0002_review_fields
0003_reprocess_queue
0004_backfill_documents
0005_processing_requests
0006_seed_historical_suppliers
```

La prueba sobre una copia de `data/processing.sqlite3` produjo:

```text
attachments 3
documents 3
extractions 3
decisions 3
suppliers 3
migrations 6
```

La base real no fue modificada durante esa prueba. El backup histórico de Gmail continúa
en `data_backup_gmail_20260803/` y no se importa automáticamente.

## Validaciones realizadas

```text
python3 -m compileall ...       OK
git diff --check               OK
pytest                         67 passed
secret scan                    PASS
private key scan               PASS
docker compose config --quiet  OK
docker build                   OK
Gunicorn 2 workers             OK
GET /health                    {"status":"ok"}
usuario del contenedor         invoice (UID 10001)
```

Las pruebas no llaman a OpenAI ni IONOS. Cubren autenticación/CSRF/cifrado, CRUD,
aliases, señales exactas, proveedor/servicio, parser PDF/imagen/cuerpo/HTML, MIME y
tamaño, políticas IMAP, multicomunidad, corruptos, idempotencia, migraciones
concurrentes, almacenamiento, revisión manual, auditoría, lock y cola manual. Las dos
pruebas añadidas el 2026-08-04 verifican que la navegación no expone secciones técnicas,
que el enlace de revisión solo aparece cuando hay atención humana pendiente y que el
formulario reducido de correo aplica correctamente la configuración IONOS.

## Decisión de experiencia de usuario

Se evaluó sustituir el campo de carpeta por un explorador de archivos nativo. No se
implementó: un navegador no puede entregar al contenedor una ruta arbitraria del PC y
Docker solo puede escribir en rutas previamente montadas. Se mantiene el campo actual.
Para producción se recomienda que el instalador monte y configure una única carpeta una
vez; la usuaria solo debería usar **Probar carpeta** y no cambiar rutas habitualmente.

## Puesta en marcha pendiente

No se ha activado el nuevo Compose sobre las cuentas reales porque faltan decisiones de
operación que no deben asumirse ni escribir secretos automáticamente. Seguir `README.md`:

1. Backup de SQLite y documentos.
2. Generar `APP_MASTER_KEY` y `APP_SECRET_KEY`; definir administrador inicial.
3. Crear/chown `data state` a `10001:10001`.
4. `docker compose up -d --build`.
5. Crear/verificar administrador.
6. `python manage.py import-mailboxes-from-env` dentro del servicio web.
7. Probar buzones, revisar proveedores importados y sincronizar carpetas IMAP.
8. Solo entonces retirar `MAILBOX_N_*` y el password inicial del entorno.

Para el corte hay que detener primero `invoice-classifier-local`; no deben coexistir dos
workers contra los mismos buzones. La preview puede retirarse sin pérdida con:

```bash
docker rm -f invoice-admin-preview
```

## Archivos de entrada

```text
web.py / invoice_classifier/webapp.py
main.py / invoice_classifier/main.py
manage.py / invoice_classifier/cli.py
invoice_classifier/admin_repository.py
invoice_classifier/migrations/
docker-compose.yml
README.md
```

## Limitaciones antes de producción

- SQLite solo debe vivir en disco local; no usar NFS/Samba/Dropbox para `state/`.
- HTTPS/proxy inverso, firewall y `COOKIE_SECURE=true` deben configurarse en producción.
- La rotación de `APP_MASTER_KEY` no está automatizada: requiere recifrar buzones de
  forma planificada.
- La detección previa es determinista y conservadora; los dudosos requieren decisión
  administrativa.
- El PDF protegido/ilegible se deriva a error/revisión; no se intenta romper cifrado.
- No hay PostgreSQL ni cola distribuida todavía; son la evolución para varios hosts/HA.
- Conviene añadir pruebas end-to-end contra un servidor IMAP de staging antes del corte,
  aunque el cliente IMAP está probado con dobles y el flujo anterior funcionó en IONOS.

No hay commits creados; todo el árbol de trabajo debe revisarse y versionarse de forma
intencionada antes del despliegue.
