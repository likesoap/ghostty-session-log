# Ghostty Session Logger (macOS)

[English](README.md) | [简体中文](README.zh-CN.md) | **Español**

*Traducido del README en inglés; si hay diferencias, prevalece la versión en inglés.*

Registra cada sesión interactiva de Ghostty (zsh). Dos partes con una única tarea cada una:

| Parte | Única tarea |
| --- | --- |
| `ghostty-session-log.zsh` | Escribe el flujo de terminal **sin procesar** (todas las secuencias de control) en `~/ghostty-logs/ghostty_<time>_<pid>_<token>.raw.log`, y evita que la sesión actual lea sus propios registros (sin procesar y de texto). |
| `ghostty-log.py` | Un demonio en segundo plano (agente de launchd) para todas las sesiones: sigue cada registro sin procesar en solo lectura y escribe junto a él una copia sin secuencias de control `…_<token>.txt`, en vivo mientras la sesión se ejecuta. Nunca modifica el registro sin procesar. |

El token aleatorio está en todos los nombres de archivo de una sesión; la protección lo usa para comparar.
Las sesiones pasadas tienen otros tokens y siguen siendo legibles.

La protección es de mejor esfuerzo, no una frontera de seguridad (los scripts, subprocesos y copias la evitan).
Se permite `open <archivo>` porque no imprime en el PTY.

## Requisitos

macOS, Ghostty, zsh, `script(1)`, python3 (`pyte` y `wcwidth` vienen incluidos en `vendor/`).

## Instalar / desinstalar

```sh
./install.sh              # instala o actualiza: añade un bloque a ~/.zshrc (se hace copia de seguridad) y reinicia el demonio
./install.sh --uninstall  # detiene el demonio, elimina el bloque y ~/ghostty-session-log; los registros se conservan
```

Luego abre una nueva ventana de Ghostty. Vuelve a ejecutar `./install.sh` después de
actualizar los archivos (por ejemplo, tras `git pull`): copia los archivos y reinicia
el demonio en ejecución, así que no hace falta reiniciarlo por separado.

## El demonio

`install.sh` escribe `~/Library/LaunchAgents/com.ghostty-session-log.daemon.plist`
y lo inicia; launchd lo mantiene en ejecución y lo reinicia tras un fallo o al iniciar sesión.

- Cada `*.raw.log` es una tarea. Se renderiza desde el principio y se sigue mientras
  la sesión está viva, así que las sesiones que se abren y cierran en menos de un segundo,
  o mientras el demonio estaba detenido, se renderizan en cuanto vuelve a mirar.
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

Mientras Ghostty está en ejecución, el demonio marca cada `*.raw.log` como solo añadir
(`chflags uappnd`, que `ls -lO` muestra como `uappnd`). La grabación sigue creciendo,
pero `rm`, `mv` (también al mover a la papelera) y el truncado (`: > archivo`) fallan
con «Operation not permitted». La lectura no se ve afectada. Solo se bloquean los
registros sin procesar; los `.txt` se pueden borrar y editar libremente.

El bloqueo pertenece al demonio, así que solo existe mientras el demonio se está
ejecutando. Vigila el proceso de Ghostty (lo encuentra por nombre) y pone o quita los bloqueos:

| Situación | Registros sin procesar |
| --- | --- |
| Ghostty en ejecución y el demonio en ejecución | **Bloqueados**: todos, también las sesiones antiguas |
| Empieza una sesión nueva | Bloqueado tras su primera salida (ver abajo) |
| Se cierra una pestaña o ventana | Sigue bloqueado; el bloqueo depende de la app, no de la pestaña |
| **Ghostty sale** (cierre normal o fallo) | **Todos desbloqueados** de inmediato |
| El demonio arranca con Ghostty detenido | Todos desbloqueados (repara bloqueos que dejó un demonio caído) |
| El demonio arranca con Ghostty en ejecución | Todos bloqueados |
| El demonio se detiene normalmente (`launchctl bootout`, desinstalación, cierre de sesión) | Todos desbloqueados antes de salir |
| El demonio se mata (`kill -9`) o falla | Los bloqueos permanecen hasta que launchd lo reinicie y se apliquen de nuevo las reglas anteriores |
| El demonio no está instalado o no se está ejecutando | No se bloquea ni se renderiza nada |
| `./install.sh --uninstall` | Todos desbloqueados |

El registro de una sesión activa solo se bloquea cuando ha llegado su primera salida:
`script` trunca el archivo al abrirlo, y el flag haría que eso fallara y la pestaña no arrancara.

Para acceder antes a un registro, ejecuta `chflags nouappnd ~/ghostty-logs/*.raw.log`,
o cierra Ghostty. El bloqueo solo protege contra accidentes; el propietario siempre
puede quitarlo. No impide que una sesión lea su propio registro; para eso está la
protección del shell.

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
  las secuencias de escape grabadas (títulos, escrituras al portapapeles). La
  protección solo cubre el registro de esta sesión; usa el `.txt` para leer un registro.
- Los archivos siguen tu umask predeterminado. Con el `umask 022` habitual en macOS,
  otros usuarios locales pueden leerlos; ejecuta `umask 077` en el shell o
  `chmod 600 ~/ghostty-logs/*` si deben permanecer privados. Los registros nunca se
  borran automáticamente y pueden contener secretos que escribiste.
- Después de cambiar el renderizador, ejecuta `python3 test_ghostty_log.py`.
