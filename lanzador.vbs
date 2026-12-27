' Abre el lanzador de OmniDeck sin mostrar ventana de consola (lo usa el acceso directo del escritorio)
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = dir
cmd = "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & dir & "\lanzador.ps1"""
build = 0
On Error Resume Next
build = CLng(sh.RegRead("HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\CurrentBuildNumber"))
On Error GoTo 0
conhost = sh.ExpandEnvironmentStrings("%SystemRoot%") & "\System32\conhost.exe"
If build >= 17763 And fso.FileExists(conhost) Then
    cmd = """" & conhost & """ --headless " & cmd
End If
sh.Run cmd, 0, False
