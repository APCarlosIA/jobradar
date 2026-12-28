# Contribuir

## Preparar el entorno

Necesitas `git` y [uv](https://docs.astral.sh/uv/getting-started/installation/).

```bash
git clone https://github.com/APCarlosIA/jobradar.git
cd jobradar
./run.sh
```

`run.sh` crea `.env` si no existe, instala las dependencias y abre la aplicación. Desde un clon, los datos quedan en la propia carpeta del repositorio (`.env`, `jobradar.db`, `profile/` e `inbox/`), que git ignora. Para probar sin tocar los tuyos:

```bash
JOBOFFERS_HOME="$(mktemp -d)" PORT=8010 uv run joboffers
```

## Antes de enviar un cambio

```bash
uv run ruff check src tests
uv run pytest
uv run python -m jobradar eval --provider heuristic
```

Añade una prueba si cambias el comportamiento. Las pruebas usan carpetas temporales y respuestas simuladas: no deben leer tu perfil ni llamar a servicios reales.

## Reglas

- Solo datos ficticios en pruebas, ejemplos, capturas y commits. Nunca un CV, un correo o una clave reales.
- Nada de extraer datos de LinkedIn. Solo se admiten el PDF exportado, el texto pegado y las alertas que la persona recibe por correo.
- El perfil se envía únicamente a la IA elegida, y los errores no muestran claves ni datos personales.
- Interfaz, comentarios y documentación principal en español (con su espejo completo en inglés en [`README.en.md`](README.en.md)).

## Añadir una fuente

Usa una API o un RSS públicos y respeta sus condiciones.

1. Crea un módulo en [`src/jobradar/sources`](src/jobradar/sources) con una clase que herede de `JobSource`, con un atributo de clase `name` propio y cuyo `fetch()` devuelva una lista de `RawJob`. [`arbeitnow.py`](src/jobradar/sources/arbeitnow.py) es un ejemplo corto.
2. Añádela a `get_default_sources()` en [`pipeline.py`](src/jobradar/ingestion/pipeline.py).
3. Si necesita clave, decláralo en [`config.py`](src/jobradar/config.py) y en [`.env.example`](.env.example), y devuelve una lista vacía cuando falte.
4. Prueba la conversión con una respuesta simulada, como en [`test_sources.py`](tests/test_sources.py).

Para añadir una empresa de un portal ya admitido basta con una entrada en [`config/companies.yaml`](config/companies.yaml).

## Añadir un proveedor de IA

Si su API es compatible con OpenAI, no hace falta código: se configura en la página **IA**. Para otro tipo de API:

1. Crea una clase que herede de `LLMProvider` en [`src/jobradar/scoring/providers`](src/jobradar/scoring/providers), con `score_batch` y `generate_text`.
2. Regístrala en `get_provider()` y en `configured_providers()`, en [`__init__.py`](src/jobradar/scoring/providers/__init__.py).
3. Declara sus variables en [`config.py`](src/jobradar/config.py) y [`.env.example`](.env.example).
4. Añade la opción a la página **IA**: [`ai_settings.py`](src/jobradar/web/ai_settings.py), `_ai_view()` en [`routes.py`](src/jobradar/web/routes.py) y [`ai.html`](src/jobradar/web/templates/ai.html).
5. Convierte los fallos en `ProviderError` o `QuotaExhaustedError`, sin incluir la clave, el prompt ni la respuesta.

## Cambiar los estilos o HTMX

Los estilos están en [`input.css`](src/jobradar/web/static/input.css). Si cambias ese archivo o usas clases nuevas en las plantillas, regenera el CSS con [Tailwind Standalone CLI 3.4.17](https://github.com/tailwindlabs/tailwindcss/releases/tag/v3.4.17):

```bash
tailwindcss -c tailwind.config.js -i src/jobradar/web/static/input.css -o src/jobradar/web/static/tailwind.css --minify
```

HTMX es la versión 2.0.4 sin modificar. El SHA-256 de `htmx.min.js` es `e209dda5c8235479f3166defc7750e1dbcd5a5c1808b7792fc2e6733768fb447`; si la actualizas, cambia aquí la versión y el hash, y la versión en el README.

## Licencia

Al contribuir aceptas que tu cambio se publique con la [licencia MIT](LICENSE).
