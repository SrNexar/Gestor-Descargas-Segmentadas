# Mi Gestor de Descargas 1.3.1

Aplicación de escritorio para Windows con descargas segmentadas, segmentos automáticos según el peso del archivo, progreso de unión, pausa/reanudación, cancelación (con borrado de parciales), nombre automático, carpeta de destino editable e integración opcional con Microsoft Edge.

## Novedades de la versión 1.3.1
- **Corrige el bloqueo en «Conectando con el servidor…»** de la 1.3 (ocurría sobre todo en discos USB): vuelve a guardar cada trozo en su propio archivo, como en la 1.2, sin reservar un archivo gigante ni forzar escrituras al disco al empezar. Al terminar, los trozos se unen en orden.
- **Cancelar responde siempre**: se puede cancelar mientras conecta, y la sincronización del progreso con el disco ya no puede frenar la descarga ni la cancelación.
- **Reparto dinámico de segmentos (como IDM)**: cuando una conexión termina, toma la mitad pendiente del trozo más lento. Así una conexión lenta ya no frena el final de la descarga.
- **Máximo automático de 8 segmentos**: menos de 2 MB → 1, hasta 20 MB → 2, hasta 100 MB → 4 y más → 8. Puedes seguir eligiendo 16 a mano.
- **Reintentos más robustos**: si una conexión se corta pero había avanzado, el fallo no cuenta como intento perdido y otra conexión puede continuar ese trozo.
- **Reanudación segura**: el progreso se guarda cada 2 segundos y, al reanudar, se ajusta a lo que realmente hay en disco.
- **Aviso de espacio**: antes de empezar se comprueba que haya sitio para los trozos y para el archivo final unido (aproximadamente el doble del tamaño).
- **Compatibilidad**: una descarga a medias de la versión 1.2 se termina con su método original. Los restos de la 1.3 (archivo `.part` único) se descartan.
- Cualquier servidor que admita rangos usa este motor, incluso con 1 segmento. La descarga simple queda solo para servidores sin rangos.

## Novedades de la versión 1.2.0
- **Segmentos automáticos**: la opción *Auto* (predeterminada) elige los segmentos según el peso del archivo (en 1.3 el máximo automático pasó a 8). Sigues pudiendo fijar 1, 2, 4, 8 o 16 a mano. Si el servidor no admite segmentos, se usa una sola conexión.
- **Cancelar en la aplicación**: el botón *Cancelar* detiene la descarga y elimina los archivos parciales (cancelar no muestra ningún error).
- **Ventana de Edge mejorada**: el nombre del archivo se genera solo (nombre de Edge, de la URL o del tipo de archivo) y se puede editar; se puede **cambiar la carpeta** de destino y **cancelar** la descarga por completo.
- **Nombre real desde el servidor**: si Edge aún no conoce el nombre, la aplicación lo consulta al servidor (cabecera `Content-Disposition`) antes de empezar, en lugar de guardar un archivo llamado «descarga».
- **Reanudación más segura**: si quedan segmentos de una división distinta (por ejemplo, de otro número de segmentos), se descartan para no corromper el archivo.

## Cómo actualizar desde la versión 1.1
1. Cierra Edge y el gestor.
2. Copia estos archivos sobre tu carpeta del proyecto y ejecuta `.\CompilarWindows.ps1` (el conector nativo cambió: ahora abre el selector de carpeta).
3. En `edge://extensions` pulsa **Recargar** en la extensión (si cargas la misma carpeta, el ID no cambia y no hace falta volver a ejecutar `RegistrarExtensionEdge.ps1`).
4. Abre Edge de nuevo.

## Contenido
- `app.py`: interfaz gráfica Tkinter.
- `downloader.py`: motor de descarga HTTP/HTTPS.
- `assets/gestor.ico`: icono del programa y del instalador.
- `edge_extension/`: extensión Manifest V3 para Microsoft Edge.
- `native_host/native_host.py`: puente Native Messaging.
- `CompilarWindows.ps1`: genera el EXE del gestor y el conector nativo.
- `RegistrarExtensionEdge.ps1`: registra el conector en Edge para el ID de la extensión.
- `instalador.iss`: script para crear el instalador con Inno Setup.

## Ejecutar desde Python
Requiere Windows 10/11 y Python 3.13.

```powershell
python -m pip install -r requirements.txt
python app.py
```

## Crear los ejecutables
En PowerShell, desde esta carpeta:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\CompilarWindows.ps1
```

Esto genera `dist\MiGestorDescargas.exe` y `MiGestorNativeHost.exe`.

## Crear instalador
1. Instala Inno Setup desde https://jrsoftware.org/isdl.php.
2. Abre `instalador.iss` con Inno Setup Compiler.
3. Pulsa Compile (F9).
4. El instalador estará en `instalador\InstalarMiGestorDescargas.exe`.

## Activar integración con Microsoft Edge
La integración usa la API de descargas de Edge y Native Messaging. Por seguridad, la extensión no se instala silenciosamente: el usuario debe cargarla y autorizar el conector.

1. Instala Mi Gestor de Descargas.
2. Abre Edge y entra en `edge://extensions`.
3. Activa **Modo de desarrollador**.
4. Pulsa **Cargar descomprimida** y selecciona la carpeta `edge_extension` dentro de la carpeta de instalación del gestor (normalmente `C:\Program Files\Mi Gestor de Descargas\edge_extension`).
5. Copia el ID de 32 letras que muestra Edge.
6. Ejecuta `RegistrarExtensionEdge.ps1` desde la carpeta de instalación. Si PowerShell no permite ejecutarlo, abre PowerShell en esa carpeta y ejecuta:

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\RegistrarExtensionEdge.ps1
```

7. Pega el ID de la extensión cuando lo solicite el script.
8. Cierra Edge completamente y vuelve a abrirlo.

## Uso de la integración
Cuando Edge detecte una descarga HTTP/HTTPS, la pausará brevemente y mostrará una ventana donde puedes revisar el nombre del archivo (editable), la carpeta de destino (**Cambiar…**) y elegir:
- **Descargar con el gestor**: abre Mi Gestor y comienza la descarga con ese nombre y carpeta.
- **Continuar con Edge**: reanuda la descarga original del navegador.
- **Cancelar descarga**: cancela la descarga y la quita de la lista de Edge.

Marca **Recordar mi elección** para aplicar la opción seleccionada automáticamente en futuras descargas (en ese modo no se muestra la ventana, y se usa la última carpeta elegida con **Cambiar…**). Para volver a preguntar, abre `edge://extensions`, entra en los detalles de la extensión y borra sus datos de almacenamiento o desinstálala y vuelve a cargarla.

Si se cierra la ventana de elección sin seleccionar nada, la descarga vuelve a Edge.

## Limitaciones importantes
- La integración detecta descargas que Edge registra en su administrador de descargas; no intercepta todos los enlaces de páginas web.
- Algunas descargas autenticadas necesitan cookies o cabeceras de sesión. Esta versión transmite URL, nombre, tipo MIME, referente y tamaño, pero **no copia cookies ni tokens privados del navegador**. Esas descargas pueden fallar en el gestor; en ese caso, elige continuar con Edge.
- Los enlaces POST, `blob:`, streaming protegido, DRM y descargas creadas por scripts pueden no ser transferibles.
- La extensión requiere modo de desarrollador para cargarla descomprimida. Para distribución pública, habría que publicar la extensión en Microsoft Edge Add-ons o administrarla mediante políticas de empresa.
- Si se elige el gestor, Edge cancela su descarga original después de que el conector confirme que pudo abrir la aplicación.
- Usa la integración únicamente para descargar archivos a los que tengas acceso legítimo.
