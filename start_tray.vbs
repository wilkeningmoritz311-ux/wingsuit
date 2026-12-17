Set fso = CreateObject("Scripting.FileSystemObject")
root = fso.GetParentFolderName(WScript.ScriptFullName)
pyw = root & "\.venv\Scripts\pythonw.exe"
app = root & "\app.py"
If Not fso.FileExists(pyw) Then
  MsgBox ".venv fehlt. Bitte zuerst setup/venv anlegen.", 16, "Freefall Desktop"
  WScript.Quit 1
End If
Set shell = CreateObject("WScript.Shell")
shell.CurrentDirectory = root
shell.Run """" & pyw & """ -u """ & app & """", 0, False
