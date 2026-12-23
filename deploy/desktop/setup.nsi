Unicode true
Name "ZenPOS Desktop"
OutFile "ZenPOS-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\ZenPOS Desktop"
RequestExecutionLevel user
SetCompressor /SOLID lzma
Page instfiles
Section
  IfFileExists "$INSTDIR\ZenPOS.exe" 0 fresh
    MessageBox MB_OK "ZenPOS Desktop is already installed. Keep your data and follow the upgrade guide."
    Abort
  fresh:
  SetOutPath "$INSTDIR"
  SetOverwrite on
  ClearErrors
  File /r "bundle\*"
  IfErrors extraction_failed extracted
  extraction_failed:
    SetErrorLevel 1
    MessageBox MB_OK "ZenPOS installation failed while extracting program files. Business data has not been removed." /SD IDOK
    Abort
  extracted:
  CreateDirectory "$SMPROGRAMS\ZenPOS"
  CreateShortcut "$SMPROGRAMS\ZenPOS\ZenPOS Desktop.lnk" "$INSTDIR\ZenPOS.exe"
  CreateShortcut "$SMPROGRAMS\ZenPOS\ZenPOS Operator.lnk" "$INSTDIR\Operator-ZenPOS.bat"
  CreateShortcut "$DESKTOP\ZenPOS Desktop.lnk" "$INSTDIR\ZenPOS.exe"
  WriteUninstaller "$INSTDIR\Uninstall-ZenPOS.exe"
SectionEnd

Section "Uninstall"
  MessageBox MB_OKCANCEL "Close ZenPOS Desktop first. Application files will be removed; your database, keys and backups remain in LocalAppData." IDCANCEL cancel
  Delete "$DESKTOP\ZenPOS Desktop.lnk"
  Delete "$SMPROGRAMS\ZenPOS\ZenPOS Desktop.lnk"
  Delete "$SMPROGRAMS\ZenPOS\ZenPOS Operator.lnk"
  RMDir "$SMPROGRAMS\ZenPOS"
  RMDir /r "$INSTDIR"
  cancel:
SectionEnd
