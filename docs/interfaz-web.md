# Interfaz web

Una página que se abre en el navegador de este PC, con cuatro vistas (ofensas, logs, fuentes de logs y reference sets) y un chat debajo que usa el modelo que elijas. Usa las mismas herramientas y restricciones que el servidor MCP. Las vistas son de solo lectura; el chat también puede hacer cambios en ofensas.

## Abrirla

La primera vez, instala las dependencias nuevas desde la carpeta del proyecto:

```powershell
.\.venv\Scripts\python.exe -m pip install -e .
```

Con datos ficticios, sin conectarse a QRadar:

```powershell
.\.venv\Scripts\python.exe -m qradar_mcp.web --demo
```

Con tu QRadar (usa la configuración de `.env`):

```powershell
.\.venv\Scripts\python.exe -m qradar_mcp.web
```

Se abre en `http://127.0.0.1:8765`. Deja la terminal abierta mientras la uses y pulsa Ctrl+C para cerrarla. Otras opciones: `--port` y `--no-browser`.

## Idioma

La página se abre en inglés. El selector de arriba a la derecha la cambia a español y el navegador recuerda la elección. Los datos de QRadar se muestran en el idioma en que él los guarda. El chat en inglés responde en el idioma de la pregunta. Si cambias el idioma a mitad de una conversación, las instrucciones del modelo cambian al pulsar **New conversation**.

## Elegir el modelo

Pulsa **Choose model** (Elegir modelo), arriba a la derecha.

| Opción | Qué necesita | Adónde van los datos del chat |
| --- | --- | --- |
| Modelo local | LM Studio u Ollama en marcha y, si está en otra máquina, el [túnel SSH](llm-local.md) | A tu modelo. Solo acepta direcciones 127.0.0.1 |
| ChatGPT | Clave de la API de OpenAI | A OpenAI |
| Claude | Clave de la API de Anthropic | A Anthropic |
| Otro servicio web | Dirección `https://` compatible con la API Chat Completions de OpenAI (Gemini, OpenRouter, Mistral...) y su clave | A ese servicio |

Las suscripciones a ChatGPT o Claude y el uso de sus API se facturan por separado.

La clave se puede escribir en la página, donde queda en memoria hasta que cierres el programa, o guardar en `.env`, que no se sube al repositorio:

| Variable | Para |
| --- | --- |
| `OPENAI_API_KEY` | ChatGPT |
| `ANTHROPIC_API_KEY` | Claude |
| `QRADAR_CUSTOM_LLM_URL`, `QRADAR_CUSTOM_LLM_API_KEY` | Otro servicio web |
| `QRADAR_LLM_URL`, `QRADAR_LLM_MODEL`, `QRADAR_LLM_API_KEY` | Modelo local |

## Cambios en ofensas

En el chat puedes pedir una nota, un cierre o una asignación, por ejemplo "cierra la offense 123 como falso positivo". Antes de cada cambio aparece un recuadro con los datos de esa ofensa y lo que se va a hacer. Nada cambia hasta que pulses **Apply in QRadar** (Aplicar en QRadar). Comprueba el número: un modelo pequeño puede equivocarse de ofensa.

Después, una línea que escribe el programa dice si el cambio se hizo. Si no aparece, no se hizo, aunque el modelo diga lo contrario.

## Privacidad

- Las vistas van directas de QRadar a tu navegador. Ningún modelo las ve.
- El chat envía al modelo tus preguntas y los resultados de las consultas que hace para responderlas. Con un modelo en la nube, eso incluye IPs, usuarios y logs: la página pide confirmarlo antes y muestra "Cloud" (Nube) junto al modelo.
- Al cambiar de modelo empieza una conversación nueva, así que lo hablado con el modelo local no se envía a la nube.
- El programa no guarda conversaciones ni claves en disco. Los proveedores aplican sus propias políticas de retención. A OpenAI se le pide no almacenar las respuestas (`store: false`).
- Con los modelos de Claude que lo admiten, si el filtro de seguridad rechaza una pregunta, Anthropic la pasa a otro modelo de Claude.
- La página solo escucha en 127.0.0.1 y rechaza peticiones de otras webs. El texto de los logs y del modelo se muestra siempre como texto, sin enlaces ni imágenes.

## Si no abre o se queda conectando

- `No module named 'qradar_mcp'`: usa el Python del proyecto, `.\.venv\Scripts\python.exe`, no `python`.
- Puerto en uso: queda otra interfaz abierta. Ciérrala con Ctrl+C en su terminal o con el comando que muestra el programa.
- Después de actualizar el código, cierra la interfaz, vuelve a abrirla y recarga la página.

## Tiempo máximo de las búsquedas

Por defecto, una búsqueda de logs se cancela a los 60 segundos (`QRADAR_AQL_TIMEOUT_SECONDS`). En **Settings** (Ajustes) puedes elegir entre 30 segundos y 30 minutos, para la pestaña Logs y para el chat. El navegador recuerda la elección. Una búsqueda en curso se puede detener con **Stop**; al detenerla, cambiar de pestaña o cerrar la página, también se cancela en QRadar.

Para probarlo con `--demo`, busca un evento que contenga `slow`: simula una búsqueda que no termina.

## Límites

- Logs: hasta 500 filas y 7 días por búsqueda. **Edit AQL** (Editar AQL) permite escribir la consulta a mano, con las mismas restricciones.
- Reference sets: se muestran hasta 500 elementos.
- El chat recibe hasta 50 elementos por consulta con un modelo local y hasta 200 con uno en la nube. Los filtros, el orden y el total cubren siempre la lista completa. Si hay más, el modelo puede pedir la página siguiente, aunque los modelos pequeños no siempre lo hacen: la última línea de la respuesta dice cuántos se vieron.
- En búsquedas de logs, el chat recibe hasta 50 filas (local) o 200 (nube). Para contar o comparar, el modelo debe agregar en AQL.
- Cada respuesta termina con una línea `[Queried: ...]` (`[Consultado: ...]` en español) que escribe el programa, no el modelo. Si no aparece una consulta ahí, el modelo no la hizo.
