' Arranca el servidor en segundo plano (sin ventana). El registro queda en logs\servidor.log
Set fso = CreateObject("Scripting.FileSystemObject")
Set sh = CreateObject("WScript.Shell")
dir = fso.GetParentFolderName(WScript.ScriptFullName)
sh.CurrentDirectory = dir
If Not fso.FolderExists(dir & "\logs") Then fso.CreateFolder(dir & "\logs")
logfile = dir & "\logs\servidor.log"
If fso.FileExists(logfile) Then
  If fso.GetFile(logfile).Size > 5000000 Then fso.DeleteFile logfile, True
End If
cmd = "cmd /c """"" & dir & "\.venv\Scripts\python.exe"" -m uvicorn app.main:app --host 0.0.0.0 --port 8000 >> """ & logfile & """ 2>&1"""
sh.Run cmd, 0, False
