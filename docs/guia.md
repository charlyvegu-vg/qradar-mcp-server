# Guía de qradar-mcp (español)

Servidor [MCP](https://modelcontextprotocol.io) para IBM QRadar SIEM. Permite que Claude (u otro cliente MCP) consulte offenses, les agregue notas, las cierre o las asigne con tu confirmación, ejecute búsquedas AQL en Ariel y revise log sources y reference sets.

## Herramientas

| Herramienta | Qué hace | Capacidad del token |
| --- | --- | --- |
| `qradar_connection_check` | Prueba conexión y token, muestra versión de API | cualquiera |
| `qradar_system_info` | Versión del producto | System |
| `list_offenses` | Offenses con filtros (estado, magnitud, horas, texto) | Offenses |
| `get_offense` | Detalle de una offense | Offenses |
| `list_offense_notes` | Notas de analistas | Offenses |
| `list_offense_types` | Tipos de offense | Offenses |
| `list_closing_reasons` | Motivos de cierre | Offenses |
| `list_users` | Usuarios a los que asignar una offense | Admin para verlos todos; sin él, solo los que aparecen en offenses |
| `add_offense_note` | **Cambio:** agrega una nota | Offenses |
| `close_offense` | **Cambio:** cierra una offense con un motivo | Offenses |
| `assign_offense` | **Cambio:** asigna una offense a un usuario | Offenses > Assign Offenses to Users |
| `run_aql` | Consulta AQL con guardas (SELECT, ventana de tiempo, LIMIT, timeout) | Log Activity (events) / Network Activity (flows) |
| `list_ariel_databases`, `get_ariel_fields` | Catálogos y campos para AQL | Log Activity |
| `list_log_sources`, `get_log_source` | Log sources | Log Sources |
| `list_reference_sets`, `get_reference_set` | Reference sets | Reference Data |

## Cambios en offenses

Las tres herramientas marcadas como **Cambio** son las únicas que modifican QRadar. Cada una actúa sobre una sola offense y espera tu confirmación, que muestra los datos de esa offense leídos de QRadar y lo que se va a hacer. La exige el programa, no el modelo:

- Desde Claude Desktop o Claude Code se abre una ventana en este equipo (solo Windows). El botón por defecto es No, y sin respuesta en 3 minutos no se hace nada.
- En la interfaz web, la confirmación aparece en el chat. En el chat de terminal hay que escribir `si`.

En QRadar los cambios quedan a nombre del servicio autorizado del token. Una nota no se puede borrar desde aquí, y una offense cerrada no se vuelve a abrir desde aquí. Un usuario mal escrito lo rechaza QRadar.

QRadar solo da la lista completa de usuarios a un token con la capacidad ADMIN. Con otro token, `list_users` muestra los que ya tuvieron asignada o cerraron alguna offense, y avisa de que la lista es parcial. No hace falta dar ADMIN al token para asignar: basta con escribir el nombre exacto.

## Restricciones (en `src/qradar_mcp/guards.py`)

- Lista blanca de endpoints. `GET`, `POST`/`DELETE` sobre `ariel/searches` para crear y cancelar búsquedas, y `POST` sobre una offense solo para cerrarla con motivo, asignarla o agregarle una nota. Cualquier otro cambio se rechaza.
- Un cambio no se reintenta si QRadar falla a mitad: el error avisa de que hay que comprobarlo.
- Las listas devuelven como máximo `QRADAR_MAX_ITEMS` (50) elementos por llamada. Los filtros y el orden se aplican al total (se leen hasta 10.000 elementos) y, si la lista es parcial, `note` y `total` lo indican.
- AQL: solo `SELECT`; ventana `LAST n …` de hasta `QRADAR_AQL_MAX_DAYS` (7) días o `START … STOP …`; `LIMIT` añadido o acotado a `QRADAR_AQL_MAX_ROWS` (1000); cancelación tras `QRADAR_AQL_TIMEOUT_SECONDS` (60), o tras lo que pida la llamada en `timeout_seconds` hasta `QRADAR_AQL_TIMEOUT_MAX_SECONDS` (por defecto, el mismo valor); máximo `QRADAR_AQL_MAX_PARALLEL` (2) búsquedas a la vez.
- Log de auditoría a stderr: método, endpoint, código HTTP y duración. Nunca el token ni los cuerpos.

## Instalación

Requiere Python 3.11+.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

## Configuración

Copia `.env.example` a `.env` y ajusta los valores. El token se toma de `QRADAR_TOKEN` o del archivo indicado en `QRADAR_TOKEN_FILE`. `.env` y `QRADAR_TOKEN*.txt` están en `.gitignore`.

`QRADAR_VERIFY_TLS` debe ser `true` en producción. Usa `false` solo en un laboratorio aislado, si no puedes confiar en el certificado de la consola.

## Uso con Claude Code

```powershell
claude mcp add qradar -- C:\ruta\a\qradar-mcp-server\.venv\Scripts\qradar-mcp.exe
```

## Uso con Claude Desktop

En `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "qradar": {
      "command": "C:\\ruta\\a\\qradar-mcp-server\\.venv\\Scripts\\qradar-mcp.exe",
      "env": {
        "QRADAR_URL": "https://qradar.example.com",
        "QRADAR_TOKEN_FILE": "C:\\ruta\\a\\qradar-mcp-server\\QRADAR_TOKEN.txt",
        "QRADAR_VERIFY_TLS": "true"
      }
    }
  }
}
```

## Uso con un LLM local

Para que los datos no salgan a la nube, `python -m qradar_mcp.local_chat` usa estas herramientas con un modelo propio (LM Studio u Ollama). Ver [llm-local.md](llm-local.md).

## Interfaz web

`python -m qradar_mcp.web` abre en el navegador una página local con ofensas, logs, fuentes de logs y reference sets, y un chat que usa un modelo local, ChatGPT, Claude u otro servicio. Con `--demo` usa datos ficticios. Ver [interfaz-web.md](interfaz-web.md).

## Ejemplos de preguntas

- "¿Qué offenses abiertas de magnitud 5 o más se actualizaron en las últimas 24 horas?"
- "Dame el detalle de la offense 123 y explícame qué reglas la dispararon."
- "¿Cuáles son las 10 IPs de origen con más eventos en la última hora?"
- "¿Qué usuarios tuvieron más fallos de login en las últimas 6 horas?"
- "¿Qué log sources están en estado de error o llevan más de un día sin enviar eventos?"
- "¿Qué contiene el reference set 'NOMBRE_DEL_SET'?"
- "Agrega a la offense 123 la nota: revisado con el equipo de redes."
- "Cierra la offense 123 como falso positivo." / "Asigna la offense 123 a USUARIO."
- "Haz un triage de la offense 123: origen, eventos relacionados en AQL y siguiente paso recomendado."

## Pruebas

```powershell
pytest
```

Las pruebas de `tests/` validan las guardas sin conectarse a QRadar.
