# Игровая приёмка RimKit 1.6

Эти fixtures и команды намеренно рассчитаны только на RimWorld 1.6.
Приёмка RimWorld 1.7 в эту ветку не входит.

`DoorStartup` проверяет загрузку компонента двери и проход пешек в игре.
В сценарии прохода Pickle загружает свою тестовую колонию `test-colony`,
а шаг создаёт два крытых помещения с общей дверью и включает работу в PWM
для заключённого. Шаги проверяют доступ и маршрутизацию, проводят пешек
через дверь ванильной задачей `Goto` и включают запрет действием
`Prisoners: no access`. После перезагрузки `rimkit-door-locked.rws`
заключённый по-прежнему получает отказ, а колонист проходит.

`AnomalyContainment` проверяет отдельный профиль с Anomaly и ExtraMod.
Шаг создаёт человеческого `ShamblerSwarmer`, подтверждает наличие ExtraMod
`JobGiver_SexDecision`, затем вызывает `Need_Sex.NeedInterval()` до удержания,
на платформе и после освобождения. Тестовый Harmony-постфикс наблюдает
фактический запуск оригинала. Он должен выполниться в двух свободных
состояниях и быть пропущен на платформе.

## Запуск в тестовой установке

Проверь состав изолированной установки до запуска. В её `Mods/` или
Workshop должны быть Harmony, Prisoner Work Manager, PrisonerDoorsAlways,
[RimLogging 4.5.2](https://github.com/RimWorks/rimworld-logging-framework/releases/tag/v4.5.2)
и [Pickle 6.7.5](https://github.com/RimWorks/Rimworld-Pickle/releases/tag/v6.7.5).
Достаточно одного экземпляра каждого `packageId`. В тестовой установке
Steam-дерево должно иметь структуру `steamapps/common/RimWorld`.
Тестовый мод подключает `rwtest` на время прогона.
Для сценария ExtraMod установи в ту же тестовую библиотеку ExtraMod и
AnomalyCompat. При сбое графической инициализации на основном дисплее
можно использовать оконный запуск на Xvfb с `LIBGL_ALWAYS_SOFTWARE=1`.

Из корня репозитория, с `RIMWORLD_STEAMAPPS`, указывающим на тестовую
Steam-библиотеку, и доступным графическим дисплеем:

```sh
test_game="$RIMWORLD_STEAMAPPS/common/RimWorld"
"$HOME/.dotnet/dotnet" build acceptance/DoorStartup/Source/DoorStartup.csproj \
  -c Release -p:PickleAssembly="$test_game/Mods/Pickle/1.6/Assemblies/RimWorks.Pickle.dll"

bin/rwtest acceptance/DoorStartup --pickle door-startup.feature \
  --expect 'Door patch is loaded' --max 120 --keep

# Фикстура test-colony из Pickle 6.7.5 использует все пять DLC.
fixture_dlcs=ludeon.rimworld.royalty,ludeon.rimworld.ideology,ludeon.rimworld.biotech,ludeon.rimworld.anomaly,ludeon.rimworld.odyssey
bin/rwtest acceptance/DoorStartup --with "$fixture_dlcs" \
  --pickle door-access.feature --expect 'Prisoner door access survives save and reload' --max 160 --keep

"$HOME/.dotnet/dotnet" build acceptance/AnomalyContainment/Source/AnomalyContainment.csproj \
  -c Release -p:PickleAssembly="$test_game/Mods/Pickle/1.6/Assemblies/RimWorks.Pickle.dll"
bin/rwtest acceptance/AnomalyContainment --with "$fixture_dlcs" --window \
  --pickle anomaly-extra-containment.feature --expect 'ExtraMod need update is paused only during containment' --max 140 --keep
```

Если Pickle установлен в другом каталоге, передай фактический путь к
`1.6/Assemblies/RimWorks.Pickle.dll`. DLL нужна для компиляции шага
и берётся игрой из установленного Pickle при запуске. Пакет
`RimWorks.Pickle.Ref 6.7.5` содержит только reference для `net10.0`.
Шаг для RimWorld 1.6 собирается под `net472` против DLL из релиза.

`rwtest` сохраняет `Player.log`, профиль и отчёты в каталоге прогона.
Успех требует кода выхода 0, финальной `summary.json` и прохождения
конкретного сценария из `--expect`. Неудачный запуск, отсутствие
отчёта или пропущенный сценарий дают ненулевой код.
