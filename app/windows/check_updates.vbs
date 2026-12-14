Option Explicit
Dim shell, files, base, result
Set shell = CreateObject("WScript.Shell")
Set files = CreateObject("Scripting.FileSystemObject")
base = files.GetParentFolderName(WScript.ScriptFullName)
On Error Resume Next
result = shell.Run("powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & base & "\check_updates.ps1""", 0, True)
If Err.Number <> 0 Then MsgBox "Could not open OCR updater: " & Err.Description, vbCritical, "Local OCR"
