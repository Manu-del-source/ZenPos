Unicode true
Name "ZenPOS Desktop"
OutFile "ZenPOS-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\ZenPOS Desktop"
RequestExecutionLevel user
SetCompressor zlib
CRCCheck force
ShowInstDetails show
!include "x64.nsh"
!include "WinVer.nsh"
!include "FileFunc.nsh"
Var Stage
Var Previous
Var Parent
Var Result
Page instfiles

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "ZenPOS Desktop requires 64-bit Windows on an x64 PC." /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
  ${IfNot} ${AtLeastWin10}
    MessageBox MB_OK|MB_ICONSTOP "ZenPOS Desktop requires Windows 10 or 11 (64-bit)." /SD IDOK
    SetErrorLevel 1
    Abort
  ${EndIf}
FunctionEnd

Section
  # Install into a unique sibling directory. Existing files remain untouched
  # until the packaged runtime has verified every byte and native dependency.
  ${GetParent} "$INSTDIR" $Parent
  ClearErrors
  CreateDirectory "$Parent"
  GetTempFileName $Stage "$Parent"
  IfErrors stage_failed
  Delete "$Stage"
  StrCpy $Previous "$Stage.previous"
  SetOutPath "$Stage"
  SetOverwrite on
  ClearErrors
  File /r "bundle\*"
  IfErrors extraction_failed
  DetailPrint "Verifying installation and native runtime. Please wait..."
  nsExec::ExecToLog /TIMEOUT=180000 '"$Stage\resources\runtime\python.exe" -I -B "$Stage\verify_bundle.py" install-check "$Stage" --target "$INSTDIR"'
  Pop $Result
  StrCmp $Result "0" 0 verification_failed
  ClearErrors
  WriteUninstaller "$Stage\Uninstall-ZenPOS.exe"
  IfErrors extraction_failed
  # Repeat the active-process check immediately before the directory swap.
  nsExec::ExecToLog /TIMEOUT=180000 '"$Stage\resources\runtime\python.exe" -I -B "$Stage\verify_bundle.py" target-check "$Stage" --target "$INSTDIR"'
  Pop $Result
  StrCmp $Result "0" 0 verification_failed
  SetOutPath "$Parent"
  IfFileExists "$INSTDIR\." backup_existing install_new
  backup_existing:
    ClearErrors
    Rename "$INSTDIR" "$Previous"
    IfErrors replacement_failed
  install_new:
    ClearErrors
    Rename "$Stage" "$INSTDIR"
    IfErrors rollback installed
  rollback:
    IfFileExists "$Previous\*.*" 0 replacement_failed
    ClearErrors
    Rename "$Previous" "$INSTDIR"
    IfErrors rollback_failed replacement_failed
  rollback_failed:
    MessageBox MB_OK|MB_ICONSTOP "Could not restore the previous program folder automatically. It is preserved at $Previous. Your business data is untouched. Contact support." /SD IDOK
    Goto failed
  installed:
    SetOutPath "$INSTDIR"
    CreateDirectory "$SMPROGRAMS\ZenPOS"
    CreateShortcut "$SMPROGRAMS\ZenPOS\ZenPOS Desktop.lnk" "$INSTDIR\ZenPOS.exe"
    CreateShortcut "$SMPROGRAMS\ZenPOS\ZenPOS Operator.lnk" "$INSTDIR\Operator-ZenPOS.bat"
    CreateShortcut "$DESKTOP\ZenPOS Desktop.lnk" "$INSTDIR\ZenPOS.exe"
    IfFileExists "$Previous\*.*" 0 done
    DetailPrint "Previous program files retained at $Previous (business data is separate)."
    Goto done
  stage_failed:
    MessageBox MB_OK|MB_ICONSTOP "Could not create the installation staging folder. Check free space and permissions." /SD IDOK
    SetErrorLevel 1
    Abort
  extraction_failed:
    MessageBox MB_OK|MB_ICONSTOP "ZenPOS could not extract all program files. Check available disk space and the installer checksum. Business data has not been removed." /SD IDOK
    Goto failed
  verification_failed:
    MessageBox MB_OK|MB_ICONSTOP "ZenPOS could not verify program files, Windows compatibility or native dependencies, or ZenPOS is still running. PostgreSQL requires ASCII-only program and Windows profile paths (spaces allowed). See installer details or %TEMP%\ZenPOS-Setup-check.log. Your previous installation and business data have not been replaced." /SD IDOK
    Goto failed
  replacement_failed:
    MessageBox MB_OK|MB_ICONSTOP "Could not replace the program folder. Close ZenPOS, check disk space and retry. Business data is untouched." /SD IDOK
  failed:
    SetOutPath "$Parent"
    RMDir /r "$Stage"
    SetErrorLevel 1
    Abort
  done:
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
