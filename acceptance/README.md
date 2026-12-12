# Игровая приёмка RimKit 1.6

Эти fixtures и команды рассчитаны на RimWorld 1.6 с `net472`, Harmony 2,
сборками Unity из игры и Pickle для 1.6.

`RuntimeProbe` использует два отдельных сценария. Один считывает активные
моды, карту, тики и `Door.stackLimit` непосредственно в процессе игры.
Другой записывает значение тестового компонента, сохраняет колонию,
перезагружает её и проверяет восстановленное значение.

`DoorStartup` проверяет загрузку компонента двери и проход пешек в игре.
В сценарии прохода Pickle загружает свою тестовую колонию `test-colony`,
а шаг создаёт два крытых помещения с общей дверью и включает работу в PWM
для заключённого. Шаги проверяют доступ и маршрутизацию, проводят пешек
через дверь ванильной задачей `Goto` и включают запрет действием
`Prisoners: no access`. После перезагрузки `rimkit-door-locked.rws`
заключённый по-прежнему получает отказ, а колонист проходит.

Для простой проверки загрузки своего мода достаточно
[изолированного запуска](../docs/first-run.ru.md#5-проверить-запуск).
Следующие команды относятся к тестовым модам этого репозитория.

## Запуск в тестовой установке

Проверь состав изолированной установки до запуска. В её `Mods/` или
Workshop должны быть Harmony, Prisoner Work Manager, PrisonerDoorsAlways,
[RimLogging 4.5.2](https://github.com/RimWorks/rimworld-logging-framework/releases/tag/v4.5.2)
и [Pickle 6.7.5](https://github.com/RimWorks/Rimworld-Pickle/releases/tag/v6.7.5).
Достаточно одного экземпляра каждого `packageId`. В тестовой установке
Steam-дерево должно иметь структуру `steamapps/common/RimWorld`.
Тестовый мод подключает `rimkit test` на время прогона.
При сбое графической инициализации на основном дисплее
можно использовать оконный запуск на Xvfb с `LIBGL_ALWAYS_SOFTWARE=1`.

Из корня репозитория, с `RIMWORLD_STEAMAPPS`, указывающим на тестовую
Steam-библиотеку, и доступным графическим дисплеем:

```sh
export RIMWORLD_GAME="$RIMWORLD_STEAMAPPS/common/RimWorld"
test_game="$(rimkit env game)"
rimkit doctor
dotnet build acceptance/DoorStartup/Source/DoorStartup.csproj \
  -c Release -p:Steam="$RIMWORLD_STEAMAPPS" -p:Managed="$(rimkit env managed_dir)" \
  -p:PickleAssembly="$test_game/Mods/Pickle/1.6/Assemblies/RimWorks.Pickle.dll"

rimkit test acceptance/DoorStartup --pickle door-startup.feature \
  --expect 'Door patch is loaded' --max 120 --keep

# Фикстура test-colony из Pickle 6.7.5 использует все пять DLC.
fixture_dlcs=ludeon.rimworld.royalty,ludeon.rimworld.ideology,ludeon.rimworld.biotech,ludeon.rimworld.anomaly,ludeon.rimworld.odyssey
rimkit test acceptance/DoorStartup --with "$fixture_dlcs" \
  --pickle door-access.feature --expect 'Prisoner door access survives save and reload' --max 160 --keep
```

В `DoorStartup.csproj` ссылка на Prisoner Work Manager задана через
`$(Steam)/common/RimWorld/Mods/PrisonerWorkManager/1.6/Assemblies/PrisonerWorkManager.dll`.
Для сборки проверь этот локальный путь. Одной подписки в Workshop
для такой ссылки недостаточно.

Если Pickle установлен в другом каталоге, передай фактический путь к
`1.6/Assemblies/RimWorks.Pickle.dll`. Шаг для RimWorld 1.6 собирается под
`net472` против этой DLL, а при запуске игра берёт её из установленного Pickle.

`rimkit test` сохраняет `Player.log`, профиль и отчёты в каталоге прогона.
Успех требует кода выхода 0, финальной `summary.json` и прохождения
конкретного сценария из `--expect`. Неудачный запуск, отсутствие
отчёта или пропущенный сценарий дают ненулевой код.

## RuntimeProbe через сборку, упаковку и приёмку

Выбери тестовое дерево Steam и профиль 1.6. Подготовь reference lock с
фактическими путями и SHA-256 игровых DLL, Harmony 2 и
`RimWorks.Pickle.dll` под 1.6. Для этих сценариев нужны пять DLC из профиля
совместимости `test-colony`, RimLogging и Pickle 6.7.5. В выбранном дереве
должна быть отдельная папка `Mods` для временных ссылок.
Для создания файла ссылок активируй Harmony и Pickle в тестовом профиле.
Выбери новый каталог для результатов за пределами репозитория.
Сверь пути `doctor`, в том числе Workshop, перед запуском.

```sh
export RIMWORLD_STEAMAPPS=/path/to/test/steamapps
export RIMWORLD_GAME="$RIMWORLD_STEAMAPPS/common/RimWorld"
export XDG_CACHE_HOME=/path/to/test/cache
artifacts=/path/to/test/reports
profile=/path/to/test/ModsConfig.xml
dlcs=ludeon.rimworld.royalty,ludeon.rimworld.ideology,ludeon.rimworld.biotech,ludeon.rimworld.anomaly,ludeon.rimworld.odyssey

export RIMWORLD_MODSCONFIG="$profile"
mkdir -p "$artifacts"
rimkit doctor
rimkit lock --profile "$profile" --mod rimworks.pickle=RimWorks.Pickle.dll \
  --output "$artifacts/references-1.6.json"
rimkit build acceptance/RuntimeProbe/Source/RuntimeProbe.csproj \
  --version 1.6 --references "$artifacts/references-1.6.json" --stage "$artifacts/build"
rimkit stage "$artifacts/build" --source-mod acceptance/RuntimeProbe \
  --output "$artifacts/mod" --version 1.6 --pickle-steps
rimkit check mod "$artifacts/mod"
rimkit test "$artifacts/mod" --profile "$profile" --version 1.6 --window \
  --ready RIMKIT_RUNTIME_READY --keep --output "$artifacts/rwtest.json"

rimkit accept "$artifacts/mod" --profile "$profile" --version 1.6 \
  --build-manifest "$artifacts/build/manifest.json" --ready RIMKIT_RUNTIME_READY \
  --with "$dlcs" --pickle-feature probe-state.feature \
  --pickle-scenario 'RimKit observes live game state' --probe \
  --output "$artifacts/probe.json"

rimkit accept "$artifacts/mod" --profile "$profile" --version 1.6 \
  --build-manifest "$artifacts/build/manifest.json" --ready RIMKIT_RUNTIME_READY \
  --with "$dlcs" --pickle-feature probe-save.feature \
  --pickle-scenario 'RimKit verifies persisted game state' \
  --require-save-reload --save-reload-report save-reload.json \
  --output "$artifacts/acceptance.json"
```

`--pickle-steps` кладёт единственную DLL в `Pickle/Assemblies`. Этот каталог
использует обнаружение пользовательских шагов Pickle. Файл
`save-reload.json` создаётся самой игрой в отдельной папке прогона и
проверяется вместе с сохранением. Запусти `rimkit log --json` для
`log_evidence.log_path` из отчёта. Для итогового receipt передай отчёты
приёмки и путь к отдельному save/reload отчёту из
`save_reload.evidence.path`. Формат описан в [JSON-контракте](../docs/json-contract.md).
