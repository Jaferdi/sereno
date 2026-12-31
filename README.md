<p align="center"><img src="sereno/panel/web/logo.svg" width="160" alt="Sereno"></p>

# Sereno

Asistente de voz en español que funciona en tu propio PC con Windows. Usa un modelo local (Nemotron Bolt E4B con LM Studio), así
que tus datos no salen del ordenador. Solo recurre a Claude cuando hace falta internet, cuando el modelo local falla o
mientras juegas, para dejarle la GPU al juego.

El nombre viene del sereno, que vigilaba el barrio por la noche, guardaba las llaves y cantaba la hora y el tiempo. Se le
llama diciendo «Jarvis».

<p align="center"><img src="docs/panel.png" width="820" alt="Panel de Sereno: música, estado del PC y gráficas en tiempo real"></p>

## Qué hace

- **Briefing de buenos días:** el tiempo, la agenda de hoy por horas, lo que se quedó pendiente ayer y el correo importante.
- **Correo de Gmail en solo lectura:** primero dice lo que importa y del resto solo da la cuenta. Detecta los rechazos
  aunque vengan disfrazados («sin embargo…», «no disponemos de vacantes») y lleva el seguimiento de tus candidaturas.
  Usa IMAP con `BODY.PEEK`, así que no marca nada como leído. Si le pides contestar a alguien o mandar un correo nuevo,
  lo redacta y **siempre pregunta antes de enviarlo** (SMTP con la misma contraseña de aplicación).
- **Rutinas:** «todos los días a las 8 dame el briefing» o «de lunes a viernes a las 7 y media buenos días». Se repiten
  a su hora (y si el PC estaba ocupado o apagado, siguen siendo válidas durante media hora), se pueden pausar, apagar
  una, ejecutar al momento o borrar por voz. También te dice qué órdenes le pediste hoy o ayer, y borra o aplaza un
  recordatorio concreto («quita el recordatorio de la pizza», «aplaza la pizza 10 minutos»).
- **Modo partida:** detecta el juego, libera la VRAM, se guarda los avisos hasta que acabas y te resume la sesión por voz.
- **Música y vídeo:** pone en Spotify una canción, un artista o una lista tuya por su nombre, y el último vídeo de un
  canal de YouTube.
- **El PC:** volumen, ventanas, notificaciones de Windows, recordatorios, apagado programado y búsqueda de archivos.
- **Manejar programas por voz:** «en Configuración ve a Bluetooth», «en Spotify activa el aleatorio» o «mándale un hola
  a Paco por WhatsApp». Lee los botones, pestañas y campos de la ventana con UI Automation y lleva el puntero hasta cada
  uno para que veas lo que hace; si mueves el ratón, te lo deja. WhatsApp y Discord ignoran parte de lo que se les
  pide por accesibilidad, así que ahí hace clic de verdad. Si el programa aún está cargando, espera; si no lo tienes
  instalado (WhatsApp, Discord, YouTube…), usa su web. Los mensajes los envía sin preguntar; antes de borrar, comprar,
  cerrar o llamar, sí pregunta. Nunca lee ni rellena contraseñas. La idea viene de Freefall.
- **Panel web y tablet:** botones, estado y conversación desde el móvil o una tablet de la red local, protegidos con PIN,
  instalable como app (**PWA**). Incluye **Órdenes** (qué pasó con cada orden, paso a paso, y los avisos del fondo si
  algo falla) y **Ajustes** (ciudad, voz, micrófono, modelos, avisos, dispositivos permitidos, PIN, cerrar sesión y
  arrancar con Windows sin editar el JSON a mano), además de una descarga de diagnóstico para depurar fallos.
- **Dictado y escritura:** «escribe Hola» teclea el texto literal en la ventana activa; «dicta …» hace lo mismo y es la
  forma de pasar una frase larga a cualquier campo.

## Cómo funciona

```
micrófono ─▶ openWakeWord (palabra de activación) ─▶ Parakeet (transcripción)
                                                   │
                                                   ▼
               reglas ◀──── cerebro ────▶ Nemotron Bolt en LM Studio (local)
                                │            └─▶ Claude (internet, fallos o partida en curso)
                                ▼
                    herramientas (correo, música, agenda, PC…)
                                │
                                ▼
                       Kokoro (voz) + panel web
```

El modelo local contesta con una línea por acción, escrita como una llamada (`volumen_general(nivel=30)`), y el panel la
ejecuta. Claude, que recoge lo que el local no sabe, responde en JSON con un esquema fijo de herramientas. Cuando el
modelo se equivoca de forma conocida, unas reglas le corrigen (por ejemplo, un rechazo leído como «informativo»).

## Medido, no supuesto

Un benchmark propio pasa 39 órdenes reales de voz por el modelo, tres veces cada una, y da por buena una respuesta solo
si acierta la herramienta y los datos (minutos, canción, carpeta…). Las órdenes que no pasan por el modelo, como «sube
el volumen» o «qué hora es», no cuentan:

| Modelo | Herramienta y datos | Mediana | VRAM |
| --- | --- | --- | --- |
| qwen3.5:9b | 100 % (117/117) | 1,13 s | 5,5 GB |
| llama3.1:8b | 91 % (107/117) | 1,12 s | 5,5 GB |
| gemma3:12b | 93 % (109/117) | 3,48 s | 7,5 GB |

Desde que acabas de hablar hasta que la orden llega al cerebro pasan 1,4 s de mediana, frente a 2,2 s antes. La mejora
viene de empezar a transcribir en la pausa final, sin esperar a que se cierre la grabación. Se midió con 8 órdenes de
voz sintética y el PC en reposo. Con el PC ocupado, las cifras fueron 2,8 s frente a 3,7 s.

También se mide cuántos FPS le quita a un juego tener el asistente encendido. Además hay 600 tests unitarios (uno de
ellos pasa `node --check` por el JavaScript del panel) y un lint de errores de Python en cada cambio:

```
python -m unittest discover -s tests
```

## El panel

El panel se abre en el navegador del PC, o en una tablet o un móvil de tu red, y tiene siete pestañas: música, audio,
juegos, atajos, sistema, órdenes y ajustes. A la izquierda va siempre el estado del PC: CPU, RAM, GPU, red y
temperaturas, además de un aviso si el correo o la vigilancia de fondo llevan un rato fallando. El botón redondo de
arriba abre el asistente, para escribirle o hablarle.

En **Órdenes** se ve cada orden con lo que oyó el micrófono, quién decidió (reglas, modelo local o Claude), cada paso
de una tarea en pantalla, los tiempos y el resultado; se guardan en `data/ordenes.jsonl`, así que siguen ahí tras
reiniciar. En **Ajustes** se cambian sin tocar el JSON la ciudad, la palabra de activación, su sensibilidad, el micrófono,
la voz de Kokoro y su velocidad, los avisos, los modelos, la memoria, los dispositivos autorizados, el PIN, el cierre de
sesión (en este dispositivo o en todos) y el arranque con Windows.

Solo hay un panel por configuración: si se abre un segundo (doble clic en `Iniciar panel.bat`), se cierra con un aviso
en vez de pelearse por el micrófono y `data/`. Si el puerto está ocupado, también lo dice y no deja una traza.

| Sistema | Asistente |
| --- | --- |
| <img src="docs/panel-sistema.png" width="400" alt="Pestaña sistema"> | <img src="docs/panel-asistente.png" width="400" alt="Asistente"> |

## Requisitos

- Windows 10 u 11.
- Python 3.12.
- Una GPU NVIDIA con unos 6 GB de VRAM libres para el modelo local. Sin GPU funciona, pero más lento.
- Un micrófono. Con cascos va mejor, porque no oye su propia voz.

## Instalación automática

Descarga el repo y haz doble clic en **`instalar.bat`**. El instalador:

1. instala Python 3.12 si no lo tienes (con `winget`) y las dependencias;
2. comprueba que LM Studio tiene el modelo `nemotron-3.5-bolt-e4b-artemis` y su servidor en el puerto 1235;
3. descarga los modelos de voz: Kokoro para la voz (openWakeWord descarga el de la palabra de activación la primera vez);
4. crea `panel-config.json` con un PIN aleatorio y te pregunta tu ciudad.

Puedes repetirlo las veces que quieras: lo que ya está instalado se lo salta. Para usar otro modelo, lánzalo desde una consola
con la variable `SERENO_MODELO`: `set SERENO_MODELO=otro-modelo && instalar.bat`.

Cuando termine, arranca con `Iniciar panel.bat` y abre `http://localhost:8800`.

## Instalación a mano

Si prefieres hacerlo paso a paso:


1. **Clona el repo e instala las dependencias:**

   ```
   git clone https://github.com/Jaferdi/sereno.git
   cd sereno
   pip install -r requirements.txt
   ```

2. **Instala [LM Studio](https://lmstudio.ai) y descarga el modelo `nemotron-3.5-bolt-e4b-artemis`.** Su servidor (puerto 1235) lo abre el panel, también si lo cierras después.

3. **Descarga los modelos de voz en `models/`:**

   | Carpeta | Qué es | De dónde |
   | --- | --- | --- |
   | `models/wake/oye_jarvis.onnx` | Palabra de activación propia (opcional; sin él se usa `hey_jarvis`) | Entrenado a mano |
   | `models/kokoro/` | La voz: `kokoro-v1.0.int8.onnx` (o `kokoro-v1.0.onnx`, que ocupa ~400 MB más de RAM) y `voices-v1.0.bin` | [kokoro-onnx, releases](https://github.com/thewh1teagle/kokoro-onnx/releases) |
   | `models/parakeet/` o `models/parakeet-fp32/` | Transcripción (Parakeet TDT 0.6B v3). La versión comprimida (~670 MB) solo en procesadores con VNNI (Ryzen 7000 o posterior, Intel de 11.ª generación o posterior); en el resto, la de precisión completa (~2,5 GB), porque la comprimida transcribe mal en ellos | Se descarga sola la primera vez, la que toque |
   | `models/whisper/` | Transcripción de respaldo (faster-whisper small), solo si Parakeet no carga | Se descarga sola si hace falta |

4. **Crea tu configuración:** copia `panel-config.example.json` como `panel-config.json` y cambia como mínimo lo
   siguiente (la ciudad, la voz, los modelos, los avisos, las IP permitidas, el PIN y el arranque con Windows también
   se cambian luego desde la pestaña **Ajustes** del panel):

   | Clave | Para qué |
   | --- | --- |
   | `pin` | El PIN que pide el panel desde otro dispositivo |
   | `ciudad` | Tu ciudad para el tiempo, por ejemplo `"Granada"` |
   | `allowed_ips` | Las IP de la tablet o el móvil que pueden entrar. Si está vacía, nadie de fuera entra |
   | `local_model` | Otro modelo de LM Studio, si no quieres `nemotron-3.5-bolt-e4b-artemis` |
   | `wake_word` | La palabra para llamarlo (por defecto `jarvis`) |
   | `cortar_hablando` | Si hablarle mientras responde lo corta. Por defecto no (decir «Jarvis» siempre lo corta); `"auto"` solo con cascos, `true` siempre |
   | `stt_precision` | `"auto"` (por defecto) elige el modelo de transcripción según tu procesador; `"int8"` o `"fp32"` lo fuerzan |
   | `claude_prearranque` | Al oír «Jarvis», prepara Claude aunque conteste antes el modelo local, por si la orden necesita internet. Por defecto `true` |
   | `memoria_por_significado` | Buscar lo que le pediste recordar también por significado (necesita el modelo de *embeddings*). Por defecto `true` |
   | `embedding_model` | El modelo de *embeddings* de LM Studio. Por defecto `text-embedding-nomic-embed-text-v1.5` |
   | `calendario_destino` | Dónde apunta los eventos: `"google"` o `"icloud"`. Sin ella, en Google si está enlazado y si no en iCloud |
   | `google_calendario` | En qué calendario de Google apunta. Por defecto `primary`, el principal |
   | `mic` | Nombre (o parte) del micrófono a usar; vacío = el mejor disponible |
   | `tts_voice` / `tts_speed` | Voz de Kokoro (por defecto `em_alex`) y su velocidad (0,7–1,4; por defecto 1,05) |
   | `wake_threshold` | Sensibilidad de la palabra de activación (0,3–0,95; por defecto 0,7) |
   | `tls_cert` / `tls_key` | Rutas a un certificado PEM y su clave para servir el panel por HTTPS (opcional) |

5. **Arranca** con `Iniciar panel.bat` (o `python server.py`) y abre `http://localhost:8800`.

### Opcional

- **Gmail:** activa la verificación en dos pasos, crea una
  [contraseña de aplicación](https://myaccount.google.com/apppasswords) y guárdala en `data/correo.json`:
  `{"usuario": "tu@gmail.com", "clave_app": "xxxx xxxx xxxx xxxx"}`. La cuenta se abre solo en lectura.
- **Spotify (necesita Premium):** sin él, la música se busca en YouTube. Crea una app en [developer.spotify.com](https://developer.spotify.com/dashboard) con la URI de redirección
  `http://127.0.0.1:8800/spotify/callback`. Después abre `http://localhost:8800/spotify` y pega el Client ID.
- **Calendario:** en la carpeta `agenda_dir` de la config, crea un `config.txt` con una URL de calendario ICS por
  línea. Por ejemplo, la «dirección secreta en formato iCal» de Google Calendar.
- **Apuntar eventos en Google Calendar:** en [Google Cloud](https://console.cloud.google.com) crea un proyecto, activa
  la API de Google Calendar y crea un cliente OAuth de tipo «App de escritorio» (en «Público», añádete como usuario de
  prueba). Después abre `http://localhost:8800/google` en el navegador del PC, pega su ID y su secreto y acepta. Solo
  pide permiso para crear eventos, y siempre pregunta antes de apuntar.
- **Apuntar eventos en iCloud:** crea una [contraseña específica de app](https://account.apple.com) y guárdala en
  `data/icloud.json`: `{"usuario": "tu@icloud.com", "clave_app": "xxxx-xxxx-xxxx-xxxx"}`. Añade `"calendario": "Casa"`
  si no quieres el primero. Siempre pregunta antes de apuntar.
- **Memoria por significado:** descarga un modelo de *embeddings* en LM Studio (`lms get nomic-ai/nomic-embed-text-v1.5`).
  Con él, «¿qué hago el martes?» encuentra «juega los martes» aunque no compartan palabras. Sin él, busca por
  palabras, como siempre. No lo usa mientras juegas.
- **Discord:** en Discord, Ajustes → Atajos de teclado, asigna Ctrl+Shift+M a «Activar/desactivar silencio» y
  Ctrl+Shift+D a «Activar/desactivar ensordecer». Si usas otros, cámbialos en los botones `discordmute` y
  `discorddeafen` de `panel-config.json`.
- **Internet:** con el [Claude Code CLI](https://claude.com/claude-code) instalado y con la sesión iniciada, responde
  preguntas que necesitan internet y toma el relevo mientras juegas.
- **Temperaturas:** Windows no las da sin ayuda. Abre [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor)
  y activa Options → Remote Web Server (puerto 8085). Mientras esté abierto, el panel muestra las de CPU y GPU.
- **Claude Code u otros agentes (MCP):** `claude mcp add sereno -s user -- python C:\ruta\PanelEscritorio\mcp_sereno.py`.
  Les da tres herramientas: `orden` (como si se lo dijeras), `estado` (cómo va el PC) y `decir` (lo dice en voz
  alta). Necesita el panel en marcha. Lo que pide confirmación, como apagar, no se ejecuta desde un agente.
- **Tablet o móvil:** permite su IP con `python server.py --permitir 192.168.1.50` (o desde Ajustes → Seguridad) y
  abre `http://IP-DEL-PC:8800` desde el dispositivo. El panel viaja sin cifrar por la red local: úsalo en una red de
  confianza. Los intentos de PIN fallidos se cuentan por dispositivo, así que uno ajeno no te deja fuera.
- **Arrancar con Windows:** activa «Arrancar con Windows» en Ajustes → Sistema. Crea un acceso directo en la carpeta
  Inicio que lanza el panel con `pythonw` (sin consola); desactívalo desde el mismo sitio si quieres quitarlo.
- **HTTPS en la red local (opcional):** pon en `panel-config.json` las claves `tls_cert` y `tls_key` con las rutas a un
  certificado PEM y su clave (por ejemplo, uno autofirmado). El panel sirve entonces `https://` y marca la cookie de
  sesión como `Secure`. Sin esas claves sigue por HTTP, como siempre.
- **Credenciales cifradas:** las contraseñas de aplicación y los tokens que guardan `data/correo.json`, `icloud.json`,
  `google.json` y `spotify.json` se cifran al arrancar con DPAPI de Windows, ligados a tu usuario de este PC. Si el
  fichero se copia a otro PC o lo lee otro usuario, ese valor no se descifra; los valores en claro que hubiera siguen
  funcionando y se migran solos la primera vez. El PIN se guarda hasheado (PBKDF2) en `panel-config.json`.

## Qué le puedes decir

Empieza con «Jarvis» y después la orden. Si te está respondiendo y quieres cortarle, háblale sin más.

| Para | Ejemplos |
| --- | --- |
| Empezar el día | «Buenos días», «¿qué tengo hoy?» |
| Correo | «¿Tengo correo?», «¿me ha contestado alguna empresa?», «¿cómo van mis candidaturas?», «responde a Marta que mañana lo miro» (pregunta antes de enviar) |
| Música y vídeo | «Pon Aitana», «pon mi lista del gimnasio», «pon el último vídeo de un canal» |
| El tiempo | «¿Qué tiempo hace?», «¿va a llover mañana en Sevilla?» |
| Recordatorios | «Avísame en 20 minutos de sacar la ropa», «pon una alarma a las 7 y media», «quita el recordatorio de la ropa», «aplaza la ropa 10 minutos» |
| Rutinas | «Todos los días a las 8 dame el briefing», «de lunes a viernes a las 7 y media buenos días», «¿qué rutinas tengo?», «pausa las rutinas», «haz la rutina del briefing», «cancela las rutinas» |
| Calendario | «Apúntame el dentista el martes a las 5», «el viernes cena con Ana» |
| Discord | «Silénciame en Discord», «ensordéceme» |
| El PC | «Sube el volumen», «cierra Discord», «minimiza todo», «¿cómo va el PC?» |
| Manejar un programa | «En Configuración ve a Bluetooth», «en Discord abre los mensajes con Jaime», «en Steam lanza Slay the Spire 2», «abre una pestaña nueva y busca el tiempo en Madrid» |
| Archivos | «Busca el PDF del contrato», «¿qué hay en Descargas?» |
| Memoria | «Recuerda que juego los martes», «olvida eso», «¿qué te pedí ayer?» |
| Escribir | «Escribe Hola mundo» (literal), «Dicta Hola, ¿qué tal estás?» |
| Irse a dormir | «Buenas noches»: pregunta si apaga el PC y te deja 15 s para cancelar |

Mientras juegas, Sereno libera la GPU, guarda los avisos para el final de la partida y luego te resume la sesión.

## Cómo funciona por dentro

Cada orden sigue este camino:

1. **Escuchar.** openWakeWord escucha todo el rato sin conexión, pero solo reconoce la palabra de activación. Al oírla, suena un
   aviso y empieza a grabar.
2. **Transcribir.** Parakeet pasa a texto lo que dices y comprueba que de verdad dijiste «Jarvis». Así evita que se
   despierte con la tele. Los nombres de tus programas y juegos se corrigen con lo que Sereno aprendió solo, diciéndolos
   con sus voces sintéticas (`data/nombres.json`). Si no saca nada, Silero comprueba que haya alguien hablando y no solo ruido.
3. **Decidir.** El cerebro manda la frase al modelo local (Nemotron Bolt por defecto, o el que pongas en
   `local_model`) con la lista de herramientas, y devuelve qué hacer y con qué datos. Empieza a pensar en la pausa con la
   que acabas la orden. Las órdenes claras que no hacen daño («sube el volumen», «abre Discord») las hace ya en esa
   pausa; si resulta que seguías hablando, solo queda hacer el resto. Si el modelo local no está disponible, decide con
   reglas; si hace falta internet, se lo pregunta a Claude.
4. **Hacer y responder.** El panel ejecuta la acción y Kokoro dice la respuesta frase a frase: la primera suena mientras
   prepara el resto. Si la respuesta no lleva acciones (una pregunta, algo de internet), empieza a hablar mientras el
   modelo aún la está escribiendo. Las órdenes claras, como «sube el volumen» o «qué hora es», se saltan el modelo.
   Lo que preguntes desde la tablet sigue el mismo camino.

El código está en el paquete `sereno/`, ordenado por lo que hace. En la raíz quedan solo los lanzadores
(`server.py`, `mcp_sereno.py` y los `.bat`) y lo tuyo: `panel-config.json`, `data/` y `models/`.

```
sereno/
├── app.py              Arranque: crea el estado compartido (config, voz, cerebro...) y lo pone en marcha
├── config.py           panel-config.json, PIN hasheado, sesiones con caducidad y quién puede entrar (IP, nombres)
├── ajustes.py          Qué se cambia desde la pestaña Ajustes del panel y con qué validación
├── salud.py            Fallos de los servicios de fondo (correo, juegos, notificaciones) para el panel
├── traza.py            Qué pasó con cada orden (en memoria y en data/ordenes.jsonl)
├── secretos.py         Cifrado DPAPI de las credenciales de data/
├── instancia.py        Una sola instancia del panel por configuración (mutex de Windows)
├── diagnostico.py      El ZIP de diagnóstico que se descarga desde Ajustes
├── rutas.py            Dónde están data/, models/, la config y la web
├── vigilantes.py       Hilos de fondo (con supervisor): juegos, notificaciones, correo y LM Studio
├── mcp.py              Servidor MCP para que Claude Code u otros agentes usen Sereno
├── asistente/          Entender la orden
│   ├── ordenes.py      De la orden a la respuesta: reglas, después el cerebro y, si falla, las reglas otra vez
│   ├── reglas.py       Órdenes que se entienden sin modelo: horas, volumen, apagado, navegación...
│   ├── cerebro.py      El cerebro: modelo local primero y Claude de respaldo, historial y herramientas en marcha
│   ├── herramientas.py Instrucciones, esquema de herramientas y paso de cada herramienta a una orden
│   ├── llamadas.py     Lo que contesta el modelo local: una línea por acción, escrita como una llamada
│   ├── llm.py          LM Studio y dónde está el programa de Claude
│   ├── frases.py       Qué significa un «sí», un «no» o una pregunta
│   ├── memoria.py      Lo que le pides que recuerde, en SQLite
│   ├── ejemplos.py     Ejemplos para el modelo local elegidos por significado en cada orden (ejemplos.json)
│   ├── nombres.py      Nombres de tus programas, juegos y webs aprendidos con voces sintéticas
│   └── laboratorio.py  Pruebas que se hace solo mientras no estás
├── acciones/           Lo que sabe hacer: una función por tipo de orden, registrada con @action
│   ├── __init__.py     El registro, run() y qué órdenes piden confirmación
│   ├── confirmar.py    La orden que espera tu «sí», con un token que caduca
│   ├── sonido.py, multimedia.py, sistema.py, web.py, info.py, en_pantalla.py
│   ├── botones.py      Los botones del panel
│   └── buzon.py        El correo tal como lo usa el asistente
├── voz/
│   ├── microfono.py    El micrófono por winmm
│   ├── escucha.py      Palabra de activación con openWakeWord y grabación de la orden
│   ├── transcripcion.py Parakeet/Whisper, detector de voz y transcripción adelantada
│   ├── habla.py        La voz con Kokoro, frase a frase
│   └── puente.py       Une micrófono, cerebro y voces (la del PC y la del móvil)
├── windows/            El PC: audio, teclado, procesos, ventanas, pantalla (el agente, uia.py, objetivo.py, raton.py y
│                       atajos.py, lo que hace sin modelo), archivos, notificaciones, arranque con Windows
│                       (arranque.py), lo que suena (media.ps1) y el estado (CPU, GPU, temperaturas)
├── servicios/          Fuera del PC: correo/ (Gmail: imap, envío por SMTP, clasificación, análisis, empresas,
│                       candidaturas, textos), agenda (ICS), calendario (iCloud), música (Spotify y YouTube), el tiempo
│                       (Open-Meteo), recordatorios, rutinas programadas, partidas, juegos (Steam y Epic) y uso de
│                       los botones
└── panel/
    ├── servidor.py     Servidor web: la página, su API con PIN y cookie, y enlazar Spotify
    └── web/            La página del panel y la de la tablet
```

Criterio de nombres: carpetas y módulos en español; funciones, clases y variables en inglés; lo que oye o lee el
usuario, en español.

Para añadir algo que Sereno sepa hacer, se escribe una función en `acciones/` con `@action("nombre")`; si no se puede
deshacer, se registra con `confirm=True` y pedirá tu «sí» antes de ejecutarse.

## Problemas frecuentes

| Qué pasa | Qué mirar |
| --- | --- |
| Entiende mal lo que dices, o cosas en inglés sin sentido | Mira `data/voz.log`: si «oído=» nunca empieza por una frase con mayúscula y puntuación, el transcriptor no está contestando. En procesadores sin VNNI el modelo comprimido falla; `"stt_precision": "fp32"` fuerza el de precisión completa (es lo que hace `"auto"`) |
| No se despierta | Que el micrófono sea el predeterminado de Windows. Con altavoces puede oírse a sí mismo: mejor con cascos |
| Tarda mucho o dice que no ha podido | Si el panel no puede abrir el servidor de LM Studio (puerto 1235), avisa de que «el modelo local» está fallando y `data/voz.log` dice por qué. Si está abierto (`lms ps`), que la GPU tenga VRAM libre |
| No habla por el PC | Faltan los ficheros de `models/kokoro/`. El estado del panel dice «sin kokoro» y la voz sale por el móvil |
| La tablet no entra | La consola muestra «Bloqueado: IP…». Permítela con `python server.py --permitir IP` |
| El correo da error | IMAP activado en Gmail y una contraseña de aplicación, no la de tu cuenta |
| La música sale en YouTube y no en Spotify | Spotify no está conectado en `/spotify`, o la cuenta no es Premium |
| Se corta solo mientras habla | Suena por altavoces y el micrófono lo oye. Pon `"cortar_hablando": false` |
| Las temperaturas salen vacías | LibreHardwareMonitor no está abierto o no tiene el servidor web activado |
| Dice «Ya hay un panel de Sereno abierto» | Ya hay otra ventana con la misma configuración en marcha; ciérrala o usa otra `SERENO_CONFIG` |
| Dice que no puede abrir el puerto | Otro programa usa ese puerto; cambia `port` en `panel-config.json` |
| Un servicio de fondo falla | Mira el aviso de la izquierda del panel (salud) o descarga el diagnóstico en Ajustes → Sistema |

## Privacidad

- El audio y los correos se procesan en tu PC.
- A Claude solo le llega el texto de la orden y el contexto que necesita, y solo cuando hace falta internet o mientras juegas. Nunca el audio ni tus correos.
- Cuando le pides manejar un programa, mandar un mensaje o ir a un apartado se hace sin modelo si en la ventana hay un
  solo control o chat con ese nombre. En lo demás, Claude recibe los nombres y textos de los controles de esa ventana, sin
  capturas de pantalla y sin el contenido de los campos de contraseña. Decide Claude y no el modelo local porque
  qwen3.5:9b, al pedirle «busca modo oscuro» en Configuración, aplicó el tema oscuro las dos veces que se probó.
- Las rutinas, las órdenes recientes (`data/ordenes.jsonl`) y los ajustes se guardan en tu PC.
- Al responder o mandar un correo, el texto que redacta Jarvis solo sale de tu PC después de que digas «sí».
- El PIN se guarda hasheado y las contraseñas de aplicación y tokens de `data/` se cifran con DPAPI de Windows. El ZIP
  de diagnóstico no incluye secretos (ni PIN, ni sesiones, ni los ficheros de credenciales).
- `data/`, `panel-config.json` y `models/` están en `.gitignore`.
