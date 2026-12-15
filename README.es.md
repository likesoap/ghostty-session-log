# Ghostty Session Logger (macOS)

[English](README.md) | [简体中文](README.zh-CN.md) | **Español**

*Traducido del README en inglés; si hay diferencias, prevalece la versión en inglés.*

## Propósito

Guardar un registro completo de cada sesión interactiva de Ghostty (zsh): una
captura sin procesar del flujo del terminal y una transcripción limpia en texto
plano, escritas en vivo. Una sesión nunca puede leer su propio registro, así que
este nunca se imprime de vuelta en el terminal que se está grabando (lo que
metería el registro dentro de sí mismo y reproduciría sus secuencias de escape).

## Tecnologías

| Pieza | Para qué |
| --- | --- |
| zsh | El hook, cargado desde `~/.zshrc`, que inicia la grabación |
| `script(1)` | Graba cada byte del flujo del terminal (PTY) |
| `sandbox-exec` (Seatbelt de macOS) | Impide que la sesión grabada lea sus propios registros |
| Python 3 + [pyte](https://github.com/selectel/pyte) + [wcwidth](https://github.com/jquast/wcwidth) | El demonio que convierte los registros sin procesar en texto; pyte y wcwidth vienen incluidos en `vendor/` |
| launchd, kqueue | Mantienen el demonio en ejecución; solo lo despiertan cuando pasa algo |
| Atributos extendidos, `chflags uappnd` | Estado y ancho por archivo; bloqueo de solo añadir en los registros sin procesar |
| `sh` POSIX | `install.sh` |

Requiere macOS, Ghostty, zsh y Python 3. El `python3` que trae macOS necesita las
Command Line Tools de Xcode (`xcode-select --install`); sin Python 3 se siguen
grabando los registros sin procesar, pero no se genera ningún `.txt`. Todo lo demás
viene con macOS o con este repositorio.

## Cómo funciona

```
Ghostty
└─ zsh (ejecuta el hook, sin sandbox)
   └─ exec sandbox-exec … script -q -F <registro>   mismo pid, ya en el sandbox
      └─ zsh (el shell en el que escribes)          hereda el sandbox
launchd
└─ demonio ghostty-log.py                          fuera del sandbox: lee el registro, escribe el .txt
```

1. Una ventana nueva de Ghostty inicia zsh, que carga el hook. El hook crea
   `~/ghostty-logs/ghostty_<time>_<pid>.raw.log` y guarda en él el ancho de la
   ventana como atributo extendido.
2. El hook se sustituye a sí mismo (`exec`) por `script` ejecutándose bajo
   `sandbox-exec`. `script` graba todo el flujo del terminal, secuencias de
   control incluidas, en el registro sin procesar, e inicia el shell en el que trabajas.
3. El demonio, un agente de launchd fuera de la sesión, sigue cada registro sin
   procesar en solo lectura, lo reproduce en un emulador de terminal (pyte) y
   escribe el texto visible en `ghostty_<time>_<pid>.txt`, junto a él, mientras la
   sesión se ejecuta.

El perfil del sandbox se crea para cada sesión y prohíbe leer exactamente dos
archivos, por ruta absoluta resuelta (Seatbelt compara rutas resueltas; `/tmp` es
`/private/tmp`): el registro sin procesar de esta sesión y su `.txt`.

```scheme
(version 1)
(allow default)
(deny file-read-data (literal (param "gsl_raw")) (literal (param "gsl_txt")))
```

Todo proceso iniciado en la sesión lo hereda, así que `cat`, las redirecciones,
las rutas absolutas, los subshells y los intérpretes fallan con «Operation not
permitted». La escritura (`script` añade al registro) y los metadatos (`stat`,
xattrs) siguen funcionando. El demonio y las demás ventanas están fuera del
sandbox, y las sesiones pasadas no están en el perfil, así que siguen siendo legibles.

Si falta `sandbox-exec`, la sesión arranca sin grabar y muestra un aviso, en lugar
de grabar sin protección. Lo mismo ocurre si no se puede escribir en la carpeta de
registros (por ejemplo, porque está en un disco que no está montado).

Límites: el sandbox solo cubre el árbol de procesos de la sesión; no es una
frontera de seguridad completa. Los ayudantes de fuera (`open <archivo>`, tareas
de launchd, `osascript`) aún pueden leer el registro; no imprimen en el PTY, así
que no hay bucle de realimentación. Un enlace duro al registro creado antes de que
empezara la sesión no está cubierto (la regla compara rutas, no inodos). Apple
marca `sandbox-exec` como obsoleto; si se elimina, la grabación se detiene como se
describe arriba.

## Archivos

Incluidos en este repositorio:

| Archivo | Qué es |
| --- | --- |
| `ghostty-session-log.zsh` | El hook de zsh: crea el registro sin procesar e inicia `script` en el sandbox |
| `ghostty-log.py` | El demonio de renderizado (`ghostty-log.py daemon [--once] [LOG_DIR]`) |
| `install.sh` | Instala, actualiza y desinstala |
| `test_ghostty_log.py` | Comprobaciones del renderizador, de los estados del `.txt` y del perfil del sandbox |
| `vendor/` | pyte 0.8.2 y wcwidth 0.9.6 incluidos, con sus licencias |
| `README.md`, `README.zh-CN.md`, `README.es.md` | Esta documentación |

Generados en tu equipo (`<clone>` es donde hayas clonado este repositorio; `<time>` es `YYYYmmdd_HHMMSS`; `~/ghostty-logs` es la carpeta de registros por defecto, ver [Carpeta de registros](#carpeta-de-registros)):

| Ruta | Creado por | Notas |
| --- | --- | --- |
| `<clone>/log-dir` | `install.sh` | La carpeta de registros; el hook la lee al iniciar cada sesión (git la ignora) |
| Bloque en `~/.zshrc` entre las marcas `# >>> Ghostty session logging >>>` | `install.sh` | Carga el hook |
| `~/.zshrc.bak-ghostty-<time>-<pid>` | `install.sh` | Copia de seguridad hecha antes de cada cambio en `.zshrc` |
| `~/Library/LaunchAgents/com.ghostty-session-log.daemon.plist` | `install.sh` | El agente de launchd |
| `~/ghostty-logs/ghostty_<time>_<pid>.raw.log` | Hook + `script` | Uno por sesión; xattr `com.ghostty-session-log.cols`; solo añadir mientras Ghostty se ejecuta |
| `~/ghostty-logs/ghostty_<time>_<pid>.txt` | Demonio | Transcripción en texto plano; xattr `com.ghostty-session-log.done` |
| `~/ghostty-logs/daemon.err` | launchd | Errores del demonio |

`./install.sh -a --uninstall` detiene el demonio y elimina el plist, el bloque de
`.zshrc` y `log-dir`. No borra ninguna carpeta: el clon, los registros y las
copias de seguridad de `.zshrc` se conservan. Los
registros de versiones anteriores tienen un `_<token>` extra antes de la extensión
y se siguen renderizando.

## Instalar / desinstalar

Clona el repositorio donde quieras y ejecuta el instalador desde el clon. No se
copia nada: `~/.zshrc` y el agente de launchd apuntan al clon, así que no lo muevas
mientras esté instalado (si lo mueves, ejecuta `./install.sh -a` desde el nuevo sitio).

```sh
./install.sh -h                   # ayuda: todas las opciones, con ejemplos (también sin argumentos)
./install.sh -a                   # instala o actualiza: añade un bloque a ~/.zshrc (se hace copia de seguridad) y reinicia el demonio
./install.sh -a --log-dir DIR     # lo mismo, y graba las sesiones nuevas en DIR en lugar de ~/ghostty-logs
./install.sh -a --uninstall       # detiene y elimina el demonio y el bloque; los archivos del programa y los registros se conservan
```

Sin `-a` (`--apply`) no se cambia nada: el mismo comando sin esa opción es un
ensayo que muestra lo que haría, avisos incluidos.

Ejecuta `./install.sh -a` desde un terminal que no se esté grabando, como
Terminal.app. Cada sesión grabada de Ghostty está en el sandbox y launchd se niega
a iniciar o detener el demonio desde dentro, así que el instalador se detiene ahí
sin cambiar nada.

Luego abre una nueva ventana de Ghostty. Vuelve a ejecutar `./install.sh -a` después de
actualizar el clon (por ejemplo, tras `git pull`): reinicia el demonio en ejecución
con los archivos nuevos, así que no hace falta reiniciarlo por separado.

### Carpeta de registros

Los registros van a `~/ghostty-logs` salvo que elijas otra carpeta con `--log-dir`.
La elección se guarda en `<clone>/log-dir` y se mantiene en las
actualizaciones; el resto de este README escribe `~/ghostty-logs` para la carpeta en
uso. La carpeta no puede estar dentro del clon, ni en un lugar que macOS protege
de las tareas en segundo plano: `~/Desktop`, `~/Documents`, `~/Downloads`,
`~/Library` (salvo `~/Library/Logs`, que sí sirve), iCloud Drive y los discos bajo
`/Volumes`. El demonio no tiene acceso ahí, así que se grabarían los registros sin
procesar pero no se escribiría ningún `.txt`. El instalador rechaza esa carpeta,
también si la guardó una versión anterior, y pide otra. La desinstalación olvida la elección, así que una instalación posterior
vuelve a empezar en `~/ghostty-logs`.

Cambiar la carpeta de una instalación existente afecta a las sesiones nuevas de
Ghostty; las sesiones ya abiertas siguen escribiendo en la carpeta antigua. El
instalador muestra un aviso, porque el demonio reiniciado solo vigila la carpeta
nueva: el `.txt` de las sesiones que siguen abiertas en la antigua deja de
actualizarse y sus registros sin procesar se desbloquean. Los registros existentes
no se mueven.

## El demonio

`install.sh` escribe `~/Library/LaunchAgents/com.ghostty-session-log.daemon.plist`
y lo inicia; launchd lo mantiene en ejecución y lo reinicia tras un fallo o al iniciar sesión.

- El único proceso del demonio se encarga él mismo de todos los `*.raw.log`; no
  hay una tarea aparte por archivo. Renderiza cada registro desde el principio y lo
  sigue mientras su sesión está viva, así que las sesiones que se abren y cierran en
  menos de un segundo, o mientras el demonio estaba detenido, se renderizan en cuanto
  vuelve a mirar.
- El demonio duerme en kqueue: solo se despierta cuando una sesión escribe, cuando
  termina el proceso de una sesión o cuando aparece un archivo en `~/ghostty-logs`,
  así que las sesiones inactivas no consumen CPU.
- Cada `.txt` guarda su estado en un atributo extendido (`xattr -l archivo` muestra
  `com.ghostty-session-log.done`): `rendering` mientras se escribe y, cuando la sesión
  termina, el tamaño y la fecha de modificación del registro sin procesar.
- Un `.txt` marcado como done nunca se reescribe, así que puedes editarlo. Un `.txt`
  sin marca también se deja intacto: los editores que guardan reemplazando el archivo
  pierden la marca, así que un `.txt` sin marca significa que lo editaste. Un `.txt`
  que sigue marcado como `rendering` (el demonio se detuvo a mitad de renderizado) se
  renderiza de nuevo desde el principio. Borra un `.txt` para volver a generarlo: una
  sesión terminada se reconstruye por completo en el siguiente escaneo y una sesión
  activa empieza de nuevo (ver abajo).
- El ancho del terminal se guarda en el propio registro sin procesar, como atributo
  extendido `com.ghostty-session-log.cols` (lo escribe el shell con `zsetattr` de zsh;
  puedes verlo con `xattr -l archivo`). No hay un archivo aparte y viaja con el registro
  cuando lo mueves (o lo copias con `cp -p` o el Finder). Los registros sin ese atributo
  se renderizan a 200 columnas.
  Los archivos `.cols` de versiones anteriores se trasladan a su registro sin procesar
  y se eliminan cuando arranca el demonio; un `.cols` sin registro se borra.

### Registros sin procesar bloqueados

Propósito: el registro sin procesar es la única copia completa de una sesión y, una
vez borrado, no se puede recuperar. El bloqueo evita que una grabación en curso se
borre, se mueva o se vacíe por accidente. El sandbox no cubre esto, porque solo
bloquea la lectura. Solo se bloquean los registros sin procesar; los `.txt` se
pueden editar y borrar libremente.

Cómo: mientras Ghostty se ejecuta, el demonio pone el flag de solo añadir
(`chflags uappnd`; `ls -lO` muestra `uappnd`) en cada `*.raw.log`. `script` puede
seguir añadiendo, pero `rm`, `mv` (también a la papelera) y el truncado
(`: > archivo`) fallan con «Operation not permitted». El demonio encuentra Ghostty
por su nombre y usa kqueue para saber cuándo termina.

| Situación | Registros sin procesar |
| --- | --- |
| Ghostty en ejecución | Todos bloqueados, también los de sesiones antiguas. El registro de una sesión nueva se bloquea tras su primera salida, porque `script` trunca el archivo al abrirlo |
| Ghostty se cierra o falla | Todos desbloqueados de inmediato. Para desbloquear antes, ejecuta `chflags nouappnd ~/ghostty-logs/*.raw.log` |
| El demonio se detiene (normalmente, o con `./install.sh -a --uninstall`) | Todos desbloqueados antes de salir. Si se mata, los bloqueos permanecen hasta que launchd lo reinicie |

### Empezar de nuevo un `.txt`

Borra (`rm`) o mueve (`mv x.txt archivo/`) el `.txt` de una sesión que sigue en
ejecución y el demonio continúa en un `.txt` nuevo que solo contiene lo que se escriba
a partir de entonces. Si el demonio se reinicia, renderiza la sesión entera de nuevo.
Un archivo movido pierde su marca, así que el demonio no lo vuelve a tocar.

El `.txt` de una sesión terminada que se borra o se mueve se renderiza de nuevo por
completo en el siguiente escaneo (60 s). Si un editor guarda un `.txt` activo
reemplazando el archivo, el archivo nuevo se considera tuyo y el demonio sigue
escribiendo el resto de esa sesión en la copia antigua, que ya no es visible.

```sh
launchctl print gui/$(id -u)/com.ghostty-session-log.daemon   # estado
launchctl kickstart -k gui/$(id -u)/com.ghostty-session-log.daemon   # reiniciar
```

## Notas

- Los programas de pantalla completa (`vim`, `less`, `top`, …) aparecen en el texto
  como una sola línea de marcador; usa el registro sin procesar para ellos. Si ese
  programa se mata sin restaurar la pantalla, el resto de esa sesión falta en el `.txt`.
- El `.txt` usa el ancho del inicio de la sesión (cambiar el tamaño de la ventana no
  llega al shell dentro de `script`). Las líneas que el terminal partió
  automáticamente se escriben como una sola línea, así que tu editor las ajusta; los
  saltos de línea que imprimió el propio programa se conservan. La salida llega al
  `.txt` unos 0,5 s después de detenerse (las últimas filas se retienen por si el shell
  las redibuja); la línea que sigues escribiendo aparece cuando pulsas Intro.
- Los errores del demonio van a `~/ghostty-logs/daemon.err`.
- No ejecutes `cat` sobre un registro sin procesar en un terminal en uso: reproduce
  las secuencias de escape grabadas (títulos, escrituras al portapapeles). El
  sandbox solo cubre los registros de esta sesión; usa el `.txt` para leer un registro.
- Los archivos siguen tu umask predeterminado. Con el `umask 022` habitual en macOS,
  otros usuarios locales pueden leerlos; ejecuta `umask 077` en el shell o
  `chmod 600 ~/ghostty-logs/*` si deben permanecer privados. Los registros nunca se
  borran automáticamente y pueden contener secretos que escribiste.
