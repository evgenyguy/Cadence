# Run Windows/make_installer.py to generate the exact install and removal lists.
Unicode true
RequestExecutionLevel user
ManifestDPIAware true
ManifestSupportedOS Win10
SetCompressor /FINAL zlib
SetDatablockOptimize off
SetCompress auto
AllowSkipFiles off
CRCCheck force
Name "Cadence"
OutFile "${WORK}/Cadence-Setup-x64.exe"
InstallDir "$LOCALAPPDATA\Programs\CadenceStudio"
BrandingText "Cadence  0.2.1    /    Windows x64"
VIProductVersion "0.2.1.0"
VIAddVersionKey /LANG=1033 "ProductName" "Cadence"
VIAddVersionKey /LANG=1033 "FileDescription" "Cadence setup for Windows x64"
VIAddVersionKey /LANG=1033 "FileVersion" "0.2.1"
VIAddVersionKey /LANG=1033 "ProductVersion" "0.2.1"
VIAddVersionKey /LANG=1033 "LegalCopyright" "Third-party notices are included with Cadence."

!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "Win/COM.nsh"

!define APPKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\Cadence.LocalStudio"
!define WEBKEY "Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
!define HOME "$LOCALAPPDATA\Programs\CadenceStudio"
!define MARKER "$INSTDIR\.cadence-install"
!define MUI_ICON "Windows/Cadence.ico"
!define MUI_UNICON "Windows/Cadence.ico"
!define MUI_WELCOMEFINISHPAGE_BITMAP "${WORK}/cadence.bmp"
!define MUI_WELCOMEFINISHPAGE_UNBITMAP "${WORK}/cadence.bmp"
!define MUI_TEXTCOLOR "153935"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "Install Cadence"
!define MUI_WELCOMEPAGE_TEXT "Turn music into sheet music. Open an audio file, use a microphone, or record sound playing on this PC.$\r$\n$\r$\nCadence installs for your account and processes music locally. The app and its models need about ${MIB} MB.$\r$\n$\r$\nIf Microsoft WebView2 is missing, setup will ask you before downloading it."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "Cadence is ready"
!define MUI_FINISHPAGE_TEXT "Try the included song or open your own audio. You can find Cadence in your Start menu."
!define MUI_FINISHPAGE_RUN "$INSTDIR\Cadence.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Open Cadence"
!define MUI_FINISHPAGE_SHOWREADME
!define MUI_FINISHPAGE_SHOWREADME_NOTCHECKED
!define MUI_FINISHPAGE_SHOWREADME_TEXT "Add a desktop shortcut"
!define MUI_FINISHPAGE_SHOWREADME_FUNCTION DesktopShortcut
!insertmacro MUI_PAGE_FINISH
!define MUI_UNCONFIRMPAGE_TEXT_TOP "Close Cadence before continuing. This removes the app and its shortcuts. Your saved projects, audio and exports are kept."
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "Cadence was removed"
!define MUI_FINISHPAGE_TEXT "Your projects and exports are still available where you saved them."
!insertmacro MUI_UNPAGE_FINISH
!insertmacro MUI_LANGUAGE "English"

Var Claimed
Var Mutex

!macro StopWith TEXT
    MessageBox MB_OK|MB_ICONEXCLAMATION "${TEXT}" /SD IDOK
    SetErrorLevel 1
    Abort
!macroend

!macro Initialize
    SetShellVarContext current
    SetRegView 64
    System::Call 'kernel32::CreateMutexW(p 0, i 0, w "Local\Cadence.LocalStudio.Setup") p.r0 ?e'
    Pop $1
    StrCpy $Mutex $0
    ${If} $1 == 183
    ${OrIf} $Mutex == 0
        !insertmacro StopWith "Another Cadence setup is running. Close it and try again."
    ${EndIf}
!macroend

Function .onInit
    !insertmacro Initialize
    ReadRegStr $0 HKLM "SOFTWARE\Microsoft\Windows NT\CurrentVersion" "CurrentBuildNumber"
    ${IfNot} ${IsNativeAMD64}
    ${OrIf} $0 < 19045
        !insertmacro StopWith "Cadence requires Windows 10 version 22H2 or Windows 11 on a 64-bit Intel or AMD processor."
    ${EndIf}
    ReadRegDWORD $0 HKLM "SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full" "Release"
    ${If} $0 < 528040
        !insertmacro StopWith "Install Microsoft .NET Framework 4.8 or later, then run Cadence setup again."
    ${EndIf}
    ClearErrors
    EnumRegValue $0 HKCU "${APPKEY}" 0
    ${IfNot} ${Errors}
        !insertmacro StopWith "Cadence is already registered. Use Windows Settings to uninstall it before installing this version."
    ${EndIf}
    # Never let /D redirect the installer to a preexisting folder.
    StrCpy $INSTDIR "${HOME}"
    IfFileExists "$INSTDIR\*.*" alternate
    IfFileExists "$INSTDIR" alternate ready
    alternate:
        StrCpy $INSTDIR "${HOME}-Music"
    ready:
    StrLen $0 $INSTDIR
    ${If} $0 > ${MAXROOT}
        !insertmacro StopWith "The Windows profile path is too long to safely install all the music libraries."
    ${EndIf}
FunctionEnd

Function FindWebView
    SetRegView 32
    ReadRegStr $0 HKLM "${WEBKEY}" "pv"
    ${If} $0 == ""
    ${OrIf} $0 == "0.0.0.0"
        ReadRegStr $0 HKCU "${WEBKEY}" "pv"
    ${EndIf}
    SetRegView 64
    StrCmp $0 "0.0.0.0" 0 +2
    StrCpy $0 ""
FunctionEnd

Function RequireWebView
    Call FindWebView
    StrCmp $0 "" 0 ready
    MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 "Cadence needs Microsoft Edge WebView2 to display the score.$\r$\n$\r$\nAllow the Microsoft installer to download and install WebView2 now? Choosing No cancels Cadence setup." /SD IDNO IDYES install
    SetErrorLevel 1
    Abort
    install:
        InitPluginsDir
        File "/oname=$PLUGINSDIR\MicrosoftEdgeWebview2Setup.exe" ".cache/winhost/MicrosoftEdgeWebview2Setup.exe"
        DetailPrint "Installing Microsoft Edge WebView2…"
        ExecWait '"$PLUGINSDIR\MicrosoftEdgeWebview2Setup.exe" /silent /install' $1
        Call FindWebView
        ${If} $0 == ""
            !insertmacro StopWith "WebView2 is still unavailable. Install the Microsoft Edge WebView2 Evergreen Runtime and run setup again."
        ${EndIf}
    ready:
FunctionEnd

Function DesktopShortcut
    IfFileExists "$DESKTOP\Cadence.lnk" occupied
    ClearErrors
    CreateShortcut "$DESKTOP\Cadence.lnk" "$INSTDIR\Cadence.exe"
    IfErrors occupied
    WriteINIStr "${MARKER}" "Cadence" "Desktop" "1"
    Return
    occupied:
    MessageBox MB_OK "The desktop shortcut could not be created. Open Cadence from your Start menu." /SD IDOK
FunctionEnd

# A directory junction in the app tree could point outside this installation.
# Refuse to traverse one, even if all the embedded filenames match.
!macro CheckFolder PATH
    System::Call 'kernel32::GetFileAttributesW(w "${PATH}") i.r0'
    ${If} $0 != -1
        IntOp $0 $0 & 0x410
        IntCmp $0 16 0 unsafe unsafe
    ${EndIf}
!macroend

Section "Cadence" Core
    Call RequireWebView
    CreateDirectory "$LOCALAPPDATA\Programs"
    System::Call 'kernel32::CreateDirectoryW(w "$INSTDIR", p 0) i.r0'
    ${If} $0 == 0
        !insertmacro StopWith "Cadence needs a new folder under your account. Check that $INSTDIR is available and try again."
    ${EndIf}
    StrCpy $Claimed 1
    SetDetailsPrint textonly
    DetailPrint "Installing Cadence and the local music models…"
    SetDetailsPrint listonly
    ClearErrors
    !include "${WORK}/install.nsh"
    SetOutPath "$INSTDIR"
    WriteUninstaller "$INSTDIR\Uninstall.exe"
    WriteINIStr "${MARKER}" "Cadence" "Files" "${INVENTORY}"
    IfErrors failed
    WriteRegStr HKCU "${APPKEY}" "InstallLocation" "$INSTDIR"
    WriteRegStr HKCU "${APPKEY}" "DisplayName" "Cadence"
    WriteRegStr HKCU "${APPKEY}" "DisplayVersion" "0.2.1"
    WriteRegStr HKCU "${APPKEY}" "DisplayIcon" "$INSTDIR\Cadence.exe,0"
    WriteRegStr HKCU "${APPKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
    WriteRegStr HKCU "${APPKEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
    WriteRegDWORD HKCU "${APPKEY}" "EstimatedSize" ${KIB}
    WriteRegDWORD HKCU "${APPKEY}" "NoModify" 1
    WriteRegDWORD HKCU "${APPKEY}" "NoRepair" 1
    IfErrors failed
    StrCpy $0 "Cadence"
    IfFileExists "$SMPROGRAMS\Cadence.lnk" 0 +2
    StrCpy $0 "Cadence Music"
    IfFileExists "$SMPROGRAMS\$0.lnk" failed
    WriteINIStr "${MARKER}" "Cadence" "Start" "$0"
    CreateShortcut "$SMPROGRAMS\$0.lnk" "$INSTDIR\Cadence.exe"
    IfErrors failed
    SetDetailsPrint both
    Return
    failed:
        !insertmacro StopWith "Cadence setup could not finish. Check the available disk space and your access to the Start menu."
SectionEnd

!macro Unregister
    ReadRegStr $0 HKCU "${APPKEY}" "InstallLocation"
    ${If} $0 == "$INSTDIR"
        DeleteRegValue HKCU "${APPKEY}" "InstallLocation"
        DeleteRegValue HKCU "${APPKEY}" "DisplayName"
        DeleteRegValue HKCU "${APPKEY}" "DisplayVersion"
        DeleteRegValue HKCU "${APPKEY}" "DisplayIcon"
        DeleteRegValue HKCU "${APPKEY}" "UninstallString"
        DeleteRegValue HKCU "${APPKEY}" "QuietUninstallString"
        DeleteRegValue HKCU "${APPKEY}" "EstimatedSize"
        DeleteRegValue HKCU "${APPKEY}" "NoModify"
        DeleteRegValue HKCU "${APPKEY}" "NoRepair"
        DeleteRegKey /ifempty HKCU "${APPKEY}"
    ${EndIf}
!macroend

Function .onInstFailed
    StrCmp $Claimed 1 0 unsafe
    !include "${WORK}/check.nsh"
    SetOutPath "$TEMP"
    Delete "$INSTDIR\Cadence.exe"
    !include "${WORK}/remove.nsh"
    !include "${WORK}/prune.nsh"
    Delete "$INSTDIR\Uninstall.exe"
    Delete "${MARKER}"
    RMDir "$INSTDIR"
    !insertmacro Unregister
    unsafe:
FunctionEnd

Function un.onInit
    !insertmacro Initialize
    ReadRegStr $0 HKCU "${APPKEY}" "InstallLocation"
    StrCmp "$INSTDIR" "$0" 0 unknown
    StrCmp "$INSTDIR" "${HOME}" verify
    StrCmp "$INSTDIR" "${HOME}-Music" 0 unknown
    verify:
    ReadINIStr $0 "${MARKER}" "Cadence" "Files"
    StrCmp $0 "${INVENTORY}" 0 unknown
    Return
    unknown:
        !insertmacro StopWith "Cadence could not verify this installation. No files were removed."
FunctionEnd

# Keep shortcuts that have been repurposed to open a different program.
Function un.RemoveShortcut
    Pop $4
    IfFileExists "$4" 0 done
    !insertmacro ComHlpr_CreateInProcInstance ${CLSID_ShellLink} ${IID_IShellLink} r0 ""
    ${If} $0 P<> 0
        ${IUnknown::QueryInterface} $0 '("${IID_IPersistFile}",.r1)'
        ${If} $1 P<> 0
            ${IPersistFile::Load} $1 '(r4,0).r2'
            ${If} $2 == 0
                ${IShellLink::GetPath} $0 '(.r3,${NSIS_MAX_STRLEN},0,4).r2'
                ${If} $2 == 0
                ${AndIf} $3 == "$INSTDIR\Cadence.exe"
                    Delete "$4"
                ${EndIf}
            ${EndIf}
            ${IUnknown::Release} $1 ""
        ${EndIf}
        ${IUnknown::Release} $0 ""
    ${EndIf}
    done:
FunctionEnd

Section "Uninstall"
    !include "${WORK}/check.nsh"
    SetOutPath "$TEMP"
    ClearErrors
    Delete "$INSTDIR\Cadence.exe"
    IfErrors busy
    SetDetailsPrint textonly
    DetailPrint "Removing Cadence and its local music models…"
    SetDetailsPrint listonly
    !include "${WORK}/remove.nsh"
    IfErrors busy
    !include "${WORK}/prune.nsh"
    ReadINIStr $0 "${MARKER}" "Cadence" "Start"
    ${If} $0 == "Cadence"
    ${OrIf} $0 == "Cadence Music"
        Push "$SMPROGRAMS\$0.lnk"
        Call un.RemoveShortcut
    ${EndIf}
    ReadINIStr $0 "${MARKER}" "Cadence" "Desktop"
    ${If} $0 == "1"
        Push "$DESKTOP\Cadence.lnk"
        Call un.RemoveShortcut
    ${EndIf}
    Delete "${MARKER}"
    Delete "$INSTDIR\Uninstall.exe"
    RMDir "$INSTDIR"
    !insertmacro Unregister
    SetDetailsPrint both
    Return
    busy:
        !insertmacro StopWith "Some files are in use. Close Cadence and try uninstalling again."
    unsafe:
        !insertmacro StopWith "An installation folder was replaced or redirected. No files were removed."
SectionEnd
