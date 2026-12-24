; Мастер установки приложения: папка, ярлыки, автозапуск. Внутри — установщик Velopack: он кладёт файлы, делает ярлыки и
; запись в «Приложениях» Windows, он же потом обновляет и удаляет. Мастер выбирает папку и убирает лишние ярлыки.
;   iscc /DVersion=1.2.3 /DSource=путь\<packId>-win-Setup.exe /O<папка> /F<имя> windows\installer\setup.iss
; Без окон: /VERYSILENT /SUPPRESSMSGBOXES /DIR="…" /TASKS="desktop,startmenu,autostart"
; Одинаков во всех приложениях ботов; имена этого приложения — в app.iss: Title, Exe, PackId, DataName.
; Оба файла — UTF-8 с BOM, иначе Inno Setup испортит русские буквы.

#include "app.iss"

[Setup]
AppId={#DataName}Wizard
AppName={#Title}
AppVersion={#Version}
AppPublisher=testbox017-lab
VersionInfoVersion={#Version}
; Удаление и запись в «Приложениях» — у Velopack, вторая не нужна
Uninstallable=no
PrivilegesRequired=lowest
; Уже стоит — та же папка
DefaultDirName={code:DefaultDir}
DisableDirPage=no
DisableProgramGroupPage=yes
DirExistsWarning=no
ArchitecturesAllowed=x64compatible
MinVersion=10.0.19041
WizardStyle=modern
SetupIconFile=..\App\icon.ico
; Внутри уже сжатый файл: второе сжатие только тратит время
Compression=none
; На диске — распакованное приложение и пакет, от которого считаются обновления (в [Files] мастер видит только установщик)
ExtraDiskSpaceRequired=190000000

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktop"; Description: "Ярлык на рабочем столе"; GroupDescription: "Ярлыки:"
Name: "startmenu"; Description: "Ярлык в меню «Пуск»"; GroupDescription: "Ярлыки:"
Name: "autostart"; Description: "Запускать вместе с Windows (в трее): без этого уведомления приходят, только когда вы открыли приложение сами"; GroupDescription: "Запуск:"; Flags: unchecked

[Files]
Source: "{#Source}"; DestName: "velopack-setup.exe"; Flags: dontcopy

[Run]
Filename: "{app}\current\{#Exe}.exe"; Description: "Открыть «{#Title}»"; Flags: postinstall nowait skipifsilent

[Code]
const
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{#PackId}';
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';
  RunName = '{#DataName}';   { то же имя, что в WinSetup.cs }

var
  TasksShown: Boolean;

function IsOurs(Dir: String): Boolean;
begin
  Result := FileExists(AddBackslash(Dir) + 'Update.exe') and FileExists(AddBackslash(Dir) + 'current\{#Exe}.exe');
end;

{ Папка, где приложение уже стоит, или пусто. }
function Installed: String;
begin
  Result := '';
  if RegQueryStringValue(HKCU, UninstallKey, 'InstallLocation', Result) then
  begin
    Result := RemoveBackslashUnlessRoot(RemoveQuotes(Result));
    if not IsOurs(Result) then
      Result := '';
  end;
  if (Result = '') and IsOurs(ExpandConstant('{localappdata}\{#PackId}')) then
    Result := ExpandConstant('{localappdata}\{#PackId}');
end;

function IsEmptyDir(Dir: String): Boolean;
var
  F: TFindRec;
begin
  Result := True;
  if not FindFirst(AddBackslash(Dir) + '*', F) then
    Exit;
  try
    repeat
      if (F.Name <> '.') and (F.Name <> '..') then
        Result := False;
    until (not Result) or (not FindNext(F));
  finally
    FindClose(F);
  end;
end;

{ Почему в эту папку ставить нельзя, или пусто. Velopack считает папку целиком своей: при установке и удалении стирает
  её вместе с содержимым, поэтому чужие файлы в ней недопустимы. }
function DirProblem(Dir: String): String;
var
  Was, Probe: String;
  Existed: Boolean;
begin
  Result := '';
  Dir := RemoveBackslashUnlessRoot(Dir);
  Was := Installed;
  if Was <> '' then
  begin
    if CompareText(Was, Dir) <> 0 then
      Result := 'Приложение «{#Title}» уже установлено в папке' + #13#10 + Was + #13#10#13#10 +
        'Чтобы сменить папку, сначала удалите приложение в «Параметрах Windows» → «Приложения». Настройки и подключение к боту сохранятся.';
    Exit;
  end;
  Existed := DirExists(Dir);
  if Existed and not IsEmptyDir(Dir) then
  begin
    Result := 'В папке' + #13#10 + Dir + #13#10 + 'уже есть файлы. Выберите пустую или новую папку, например' + #13#10 +
      AddBackslash(Dir) + '{#Exe}';
    Exit;
  end;
  Probe := AddBackslash(Dir) + '{#Exe}-setup.tmp';
  if ForceDirectories(Dir) and SaveStringToFile(Probe, 'x', False) then
    DeleteFile(Probe)
  else
    Result := 'Нет права записи в папку' + #13#10 + Dir + #13#10#13#10 +
      'Выберите другую: приложение обновляется само и без прав администратора, поэтому в Program Files его не поставить.';
  if not Existed then
    RemoveDir(Dir);
end;

function DefaultDir(Param: String): String;
begin
  Result := Installed;
  if Result = '' then
    Result := ExpandConstant('{localappdata}\{#PackId}');
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  { Уже стоит: сначала показать галочки такими, как сейчас, а не по умолчанию }
  if (CurPageID = wpSelectTasks) and (Installed <> '') and not WizardSilent and not TasksShown then
  begin
    TasksShown := True;
    WizardSelectTasks('!desktop,!startmenu,!autostart');
    if FileExists(ExpandConstant('{userdesktop}\{#Title}.lnk')) then WizardSelectTasks('desktop');
    if FileExists(ExpandConstant('{userprograms}\{#Title}.lnk')) then WizardSelectTasks('startmenu');
    if RegValueExists(HKCU, RunKey, RunName) then WizardSelectTasks('autostart');
  end;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Problem: String;
begin
  Result := True;
  if CurPageID <> wpSelectDir then
    Exit;
  Problem := DirProblem(WizardDirValue);
  Result := Problem = '';
  if not Result then
    SuppressibleMsgBox(Problem, mbError, MB_OK, IDOK);
end;

{ Сама установка. Здесь, а не в [Run]: при ошибке мастер покажет её и не скажет «готово». }
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
  Dir, Log: String;
begin
  Dir := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
  Result := DirProblem(Dir);
  if Result <> '' then
    Exit;
  WizardForm.PreparingLabel.Caption := 'Устанавливаю «{#Title}»…';
  WizardForm.PreparingLabel.Visible := True;
  WizardForm.Refresh;
  ExtractTemporaryFile('velopack-setup.exe');
  Log := ExpandConstant('{%TEMP}\{#Exe}-setup.log');
  if not Exec(ExpandConstant('{tmp}\velopack-setup.exe'), '--silent --log "' + Log + '" --installto "' + Dir + '"', '',
    SW_SHOWNORMAL, ewWaitUntilTerminated, Code) then
    Result := 'Установщик не запустился: ' + SysErrorMessage(Code)
  else if (Code <> 0) or not IsOurs(Dir) then
    Result := 'Установка не удалась (код ' + IntToStr(Code) + '). Подробности: ' + Log;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep <> ssPostInstall then
    Exit;
  { Velopack делает оба ярлыка, лишние убираем. Обновление убранные не возвращает (проверяется в CI). }
  if not WizardIsTaskSelected('desktop') then
    DeleteFile(ExpandConstant('{userdesktop}\{#Title}.lnk'));
  if not WizardIsTaskSelected('startmenu') then
    DeleteFile(ExpandConstant('{userprograms}\{#Title}.lnk'));
  if WizardIsTaskSelected('autostart') then
    RegWriteStringValue(HKCU, RunKey, RunName, '"' + ExpandConstant('{app}\current\{#Exe}.exe') + '" --tray')
  else
    RegDeleteValue(HKCU, RunKey, RunName);
end;
