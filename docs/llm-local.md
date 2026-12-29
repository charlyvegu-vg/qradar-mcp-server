# Usar QRadar con un LLM local

Opción adicional a Claude: las preguntas y los datos de QRadar los procesa un modelo que corre en la Mac mini, sin servicios de nube.

```
QRadar <--VPN/HTTPS--> este PC (MCP + chat local) <--túnel SSH--> Mac mini (LM Studio + modelo)
```

La Mac no necesita llegar a QRadar y nunca recibe el token. Sí recibe las preguntas y los resultados de las consultas. Claude Desktop y Claude Code siguen igual; lo que preguntes desde ellos sí va a la nube.

## 1. En la Mac mini (una sola vez)

1. Instala [LM Studio](https://lmstudio.ai/download) (requiere macOS 14 o posterior) y ábrelo.
2. Descarga el modelo `google/gemma-4-12b` (unos 7,4 GB). Alternativa: `qwen/qwen3.5-9b` (unos 7 GB).
3. En los ajustes del servidor deja **desactivado** "Serve on Local Network": el modelo solo escuchará en la propia Mac.
4. Deja LM Link desactivado y no uses modelos de nube ni búsqueda web.
5. Activa Ajustes del Sistema > General > Compartir > Sesión remota, solo para tu usuario.

Para cargar el modelo y encender el servidor, en la Terminal de la Mac:

```bash
lms load google/gemma-4-12b -c 16384 --parallel 1
lms server start --port 1234 --bind 127.0.0.1
```

Con 16 GB de memoria cierra Chrome y lo que no uses. No subas el contexto a 32768: pediría unos 12 GB, y con 16384 la Mac ya tuvo que usar disco como memoria. Los límites de `local_chat.py` están ajustados a 16384.

Para que la Mac no se duerma y corte el túnel (esto la mantiene despierta 4 horas):

```bash
caffeinate -i -t 14400
```

## 2. En este PC (cada vez)

Abre el túnel y deja esa ventana abierta. Cambia `usuario` e `IP_DE_LA_MAC` por los tuyos:

```powershell
ssh -N -L 127.0.0.1:1234:127.0.0.1:1234 usuario@IP_DE_LA_MAC
```

La primera vez, `ssh` muestra la huella de la Mac. Compárala antes de aceptar con la que da este comando en la Mac: `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`.

En otra ventana, desde la carpeta del proyecto, prueba primero el modelo con datos ficticios (no toca QRadar). Comprueba que usa las herramientas y que escribe AQL válido:

```powershell
.\.venv\Scripts\python.exe -m qradar_mcp.local_chat --check
```

Si sale bien, abre el chat:

```powershell
.\.venv\Scripts\python.exe -m qradar_mcp.local_chat
```

El chat muestra cada herramienta que usa el modelo y con qué argumentos. Para comprobar una cifra, revisa ahí el AQL.

## Configuración opcional (`.env`)

| Variable | Para qué | Por defecto |
| --- | --- | --- |
| `QRADAR_LLM_MODEL` | Modelo que se usa. Necesario si hay varios descargados, como ocurre en LM Studio. En este PC: `google/gemma-4-12b` | el único disponible |
| `QRADAR_LLM_URL` | Servidor compatible con la API de OpenAI. Solo acepta 127.0.0.1 | `http://127.0.0.1:1234/v1` |
| `QRADAR_LLM_API_KEY` | Token, si activas la autenticación en LM Studio | vacío |

El chat baja los límites a 50 elementos por lista, en forma de tabla con los campos principales, y 50 filas por AQL, porque el contexto del modelo es menor. Para cambiarlos, define `QRADAR_MAX_ITEMS` o `QRADAR_AQL_MAX_ROWS` en el entorno de la terminal (los de `.env` no se aplican aquí).

## Privacidad

- El chat rechaza direcciones que no sean locales y nombres de modelo de nube de Ollama, ignora los proxies del sistema y no guarda la conversación en disco.
- LM Studio [declara](https://lmstudio.ai/app-privacy) que no incluye telemetría y que no trata el contenido de los chats salvo en sus servicios de nube. Sí se conecta para buscar actualizaciones y para buscar o descargar modelos.
- Una vez descargado el modelo, LM Studio [funciona sin internet](https://lmstudio.ai/docs/app/offline). Para comprobarlo, bloquea la salida a internet de la Mac y repite `--check`.
- LM Studio guarda texto de las conversaciones en `~/.lmstudio/server-logs`, dentro de la Mac. Con datos reales, borra esos archivos de vez en cuando.

## Qué esperar

Medido desde este PC con la Mac mini M4 de 16 GB y datos ficticios: unos 10 a 12 tokens por segundo, y entre 30 y 90 segundos por pregunta con las 13 herramientas de lectura que había entonces.

- Con los ejemplos de AQL que incluye el chat, las consultas de las pruebas fueron válidas. Si el modelo usa tiempos de otro SQL (`now() - 24h`), el chat le explica el error antes de llegar a QRadar.
- En la primera prueba de triage dijo haber analizado eventos que no consultó. Tras cambiar las instrucciones no se repitió en tres intentos, pero puede volver a pasar. Por eso cada respuesta termina con una línea `[Consultado: ...]` que escribe el programa, no el modelo. Si dice "No se consultaron eventos", no te fíes de lo que afirme sobre ellos.
- A veces olvida una condición de la pregunta, como "más de 100". Compara la consulta con lo que pediste.

Un modelo de este tamaño sirve para listar y resumir offenses, consultar log sources y hacer AQL sencillo. En investigaciones de varios pasos y AQL complejo fallará más que Claude: revisa las consultas y no tomes decisiones solo con su respuesta.

Con Ollama también funciona (`QRADAR_LLM_URL=http://127.0.0.1:11434/v1` y el túnel al puerto 11434). En ese caso [desactiva su nube](https://docs.ollama.com/faq) con `"disable_ollama_cloud": true` en `~/.ollama/server.json` y sube su contexto por defecto.
