# Первый запуск RimKit для RimWorld 1.6

Начни с проверки на файлах из репозитория. Дальше можно открыть свой мод,
создать учебный или подключить модель. Для первых двух шагов игра,
OpenCode и модель не нужны.

## 1. Подготовить терминал

Если уже есть копия ветки `development/1.6`, открой терминал в её корне
рядом с `requirements.txt`. Для новой копии выбери папку для проектов
вне игры, Workshop и папки с сохранениями. Понадобятся Git для клонирования,
Python с модулем `venv` (в CI используется 3.12) и [ripgrep](https://github.com/BurntSushi/ripgrep#installation).

```sh
git clone --branch development/1.6 https://github.com/AcuteSoul/RimKit.git
cd RimKit
```

Выбери один блок. Виртуальное окружение появится рядом с RimKit.
Настройки действуют в текущем терминале.

### Linux, Bash

```bash
python3 -m venv ../.venv-rimkit
source ../.venv-rimkit/bin/activate
python -m pip install -r requirements.txt
export RIMKIT_ROOT="$PWD" PATH="$PWD/bin:$PATH"
```

В новом терминале из корня RimKit повтори строки `source` и `export`.

### Windows, PowerShell

```powershell
py -3 -m venv ..\.venv-rimkit
$env:RIMKIT_PYTHON = (Resolve-Path ..\.venv-rimkit\Scripts\python.exe).Path
& $env:RIMKIT_PYTHON -m pip install -r requirements.txt
$env:RIMKIT_ROOT = $PWD.Path
$env:Path = "$env:RIMKIT_ROOT\bin;$env:Path"
```

Если нет `py`, в первой строке используй `python` вместо `py -3`.
В новом терминале из корня RimKit повтори три строки, начинающиеся
с `$env:`. Переменная `RIMKIT_PYTHON` указывает на тот же интерпретатор,
в который установили `lxml`.

## 2. Проверить инструмент на знакомой механике

Из корня RimKit выполни команды по очереди. Для отчёта выбери свободное имя.

```sh
rimkit --help
rimkit bench smoke --output ../rimkit-smoke.json
rimkit examples jobs --in templates --uses Reserve
```

Ожидай `7/7 checks` и строку `TryMakePreToilReservations -> Reserve`.
Проверка прогоняет небольшие примеры. Она ничего не говорит об установке игры.

С [SDK .NET 8 или новее](https://dotnet.microsoft.com/download/dotnet/8.0)
можно проверить, почему задание не должно повторяться после завершения.

```sh
rimkit examples workgiver --in templates --uses CanReserve
rimkit state templates pending
rimkit check mechanics templates
```

Открой [job_driver.cs](../templates/job_driver.cs) и сравни с выводом.

- В `HasJobOnThing` пешка проверяет возможность резерва через `CanReserve`.
  Саму попытку резерва выполняет драйвер через `Reserve`.
- Поле `pending` принадлежит `MyMod.CompInspect`. Метод `Request()` ставит
  флаг, `Complete()` снимает его в последнем действии задания. Отмена до
  этого действия должна оставить заявку. Ключ сохранения — `inspectionPending`.
- В шаблоне ещё нет источника заявок и полезного эффекта работы.
  Результат `checked` означает, что известные признаки риска не найдены.
  Чтобы увидеть работу в игре, понадобятся ещё [XML и код мода](templates.md#a-job-that-runs-once-per-request).

Первый запуск анализа C# собирает служебную программу RimKit.
Для разбора исходников сам мод собирать не требуется.

## 3. Подключить игру

Открой RimWorld 1.6 хотя бы один раз для создания профиля.
Посмотри, какие пути выбраны.

```sh
rimkit env
rimkit doctor
```

Сверь `game` с папкой, содержащей `Version.txt`, `managed_dir` с папкой
игровых DLL, `mods_config` с нужным профилем. Если путь неверен, укажи
только нужные переменные, подставив свои пути, и повтори обе команды.

```bash
export RIMWORLD_GAME="/path/to/RimWorld"
export RIMWORLD_MODSCONFIG="/path/to/Config/ModsConfig.xml"
```

```powershell
$env:RIMWORLD_GAME = "D:\Games\RimWorld"
$env:RIMWORLD_MODSCONFIG = "D:\Profiles\Test\Config\ModsConfig.xml"
```

Для отдельной библиотеки Workshop можно задать `RIMWORLD_WORKSHOP`
до папки `294100`. Если нужны обычные логи, проверь также `RIMWORLD_DATA`.
Один путь до профиля не переносит папку данных.

`doctor` проверяет сразу всё окружение. Например, отсутствие SDK даст
`FAIL`, хотя поиск по XML доступен. Для проверки конкретного профиля
и поиска игрового определения попробуй следующие команды.

```sh
rimkit find --context ludeon.rimworld
rimkit find -d Steel
```

Для поиска по игровому C# нужен [слепок из установленной DLL](decompilation.md).
Для XML и анализа своих исходников этот шаг можно пропустить.

## 4. Открыть мод

**Существующий мод.** Перейди в рабочую копию, где лежит `About/`.
Пропусти создание. Установленный мод можно сначала изучить без правок
через `rimkit find --context author.mod`, подставив его `packageId`.

**Новый учебный мод.** Из корня RimKit создай отдельную папку.
Для проекта C# добавь `--csharp` к первой команде сразу. Если хочешь
пройти пример с XML ниже, оставь команду как есть.

```sh
rimkit new ../MyMod --package me.mymod
cd ../MyMod
```

Теперь из корня мода проверь его структуру и выбранные папки.

```sh
rimkit check mod .
rimkit find --context .
```

Сверь `root`, `load folders` и активность. Для новой копии вне игры
`inactive packageId` ожидаем. При наличии установленной копии с тем же
ID обязательно проверь, из какой папки взяты данные.

### Пример с XML

Только в новом учебном моде открой [patch_replace.xml](../templates/patch_replace.xml).
Сначала посмотри `rimkit find -d Steel`. Первая операция примера требует,
чтобы у самого Steel был узел `statBases/MarketValue`. Если это так,
скопируй файл в `1.6/Patches/Steel.xml` учебного мода и выполни команды.

```sh
rimkit check .
rimkit check --json --history patch 1.6/Patches/Steel.xml
rimkit find -d Steel --effective --mod .
rimkit check conflicts --mod .
```

При полном успешном воспроизведении патча ищи `MarketValue` со значением
`3.0` и `stackLimit` со значением `150`. Патч меняет собственный узел
`stackLimit` или добавляет его на Steel, если узел отсутствует до наследования.
Если есть общий родитель, подставь его `Name` в
`rimkit find -d NAME --impact --mod .` и посмотри значение у соседнего
определения через `--effective`. Родитель и сосед должны остаться прежними.

Если вывод предупреждает о неполном воспроизведении, разбери первую
непроверенную операцию. Неактивный мод инструмент примеряет в конце
выбранного порядка загрузки. [Здесь описаны ограничения](effective.md).

### Пример с C#

Для мода, созданного с `--csharp`, нужны игровой профиль 1.6, активный
Harmony (`brrainz.harmony`), SDK .NET 8+ и доступные сборки для `net472`.
Первое восстановление зависимостей может потребовать доступа к NuGet.
Выполняй сборку только для доверенного проекта.

Сборщик записывает в манифест текущий коммит Git и повторно проверяет
его после сборки. `rimkit new` не создаёт репозиторий. Для новой заготовки
в отдельной папке без репозитория один раз выполни команды ниже. У Git
должны быть настроены имя и почта автора. Проверь список файлов перед
локальным коммитом. В проекте, где уже есть коммиты, пропусти этот блок.

```sh
git init
git add About LoadFolders.xml 1.6 Source AGENTS.md .gitignore
git status --short
git commit -m "Create RimWorld 1.6 mod scaffold"
```

Затем из корня мода выполни проверку и сборку.

```sh
rimkit check .
rimkit build .
rimkit template job-driver
```

После сборки проверь DLL в `1.6/Assemblies/` и файл ссылок
`.rimkit/references-1.6.json`. Последняя команда возвращает JSON.
В `content` лежит код, в `must_implement` указано, что ещё нужно дописать.
Команда не вставляет код в проект. После правок собери DLL заново.

Для своего задания подставь его `defName` в `rimkit trace . NAME --compact`.
Возможен код выхода 1 со статусом `unchecked`, даже если найдены нужные строки.
Сверь объявления XML, предполагаемые вызовы и то, что осталось неизвестным.
Для скрипта используй [полный отчёт](json-contract.md#trace-and-cached-evidence)
с `--json` вместо `--compact`.

## 5. Проверить запуск

Сначала выполни `rimkit test . --dry`. Для этого шага **даже XML-моду**
нужен установленный Harmony. Проверь порядок пакетов и `link needed`.
Это минимальный набор с зависимостями. Дополнительные пакеты задаются
через `--with id.one,id.two`. Если в игре уже есть другой экземпляр с тем же
`packageId`, запуск остановится.

Закрой RimWorld самостоятельно. Если зависимости из Workshop, запусти Steam.
Для реальной проверки доверенного мода выполни команды по очереди.

```sh
rimkit test . --window --keep
rimkit log --last-test
```

Инструмент создаёт отдельные данные и журнал, при необходимости временно
подключает мод через ссылку в игровой папке `Mods/`. Для проверки поведения
нужен отдельный опыт в игре. Например, отмени задание во время ожидания,
проверь повторную выдачу, выполни его до конца и проверь состояние после
сохранения и загрузки. Для автоматизации смотри [приёмку](../acceptance/README.md).

## 6. Попробовать с небольшой моделью

Этот шаг необязателен. После [настройки OpenCode и сервера](setup.md#opencode-optional)
запусти из мода `rimcode mcp list`, затем `rimcode agent list`.
Для первой пробы удобно дать узкое задание, ответ на которое уже известен.

```sh
rimcode run "Ничего не меняй. Через rimkit find --context . назови packageId, активность и папки загрузки. Укажи источник."
```

Сравни с ручным выводом. Просьба ничего не менять сама по себе не ограничивает
права агента. Для пробы используй рабочую копию. Модель может вызывать CLI
из терминала, даже когда MCP предоставляет только поиск.
Чтобы отдельно проверить понимание механик без доступа модели к проекту,
из рабочей папки для отчётов выполни
`rimkit bench understand --scenario mechanics --export task.txt`.
[Как оценить ответ](../bench/README.md#mechanics-exercise).

Если что-то не получается, смотри [диагностику](troubleshooting.md).
Для разбора пригодятся сама команда, рабочая папка, статус и первое
содержательное предупреждение. Удали личные пути перед отправкой отчёта.
