Option Explicit
Dim shell, files, base, command
Set shell = CreateObject("WScript.Shell")
Set files = CreateObject("Scripting.FileSystemObject")
base = files.GetParentFolderName(WScript.ScriptFullName)
command = """" & base & "\LocalPassportOCR.exe"""
shell.Run command, 0, False
