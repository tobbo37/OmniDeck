' Arranca OmniDeck (servidor + icono junto al reloj) SIN mostrar ninguna ventana.
' Lo usa la tarea de inicio de Windows y el lanzador. En Windows 10 (1809) y 11 usa conhost --headless, que evita que
' aparezca una consola de PowerShell en blanco cuando Windows Terminal es la terminal predeterminada.
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = dir
cmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & dir & "\bandeja.ps1"""
build = 0
On Error Resume Next
build = CLng(sh.RegRead("HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\CurrentBuildNumber"))
On Error GoTo 0
conhost = sh.ExpandEnvironmentStrings("%SystemRoot%") & "\System32\conhost.exe"
If build >= 17763 And fso.FileExists(conhost) Then
    cmd = """" & conhost & """ --headless " & cmd
End If
sh.Run cmd, 0, False
