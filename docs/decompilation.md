# Декомпиляция RimWorld и поиск API

`Assembly-CSharp.dll` из установленной игры — исходная точка для проверки
типов, сигнатур и ванильного поведения. ILSpy восстанавливает читаемый C#.
Храни слепок вне Git. Уточни путь к игровым DLL через
`rimkit env managed_dir`. Определения сверяй с XML из `Data` и модов.

Для поиска типа и его членов `rimkit find` сначала использует метаданные.
Если пришлось перейти к поиску по исходникам, в JSON появится
`lookup: source_text`. Для точной сигнатуры в конкретной DLL используй
`--signature`. Для поиска тела метода по тексту через `find -s` нужен слепок.
Свой C# можно исследовать через `rimkit examples jobs --in Source`
без декомпиляции игры.

## Получить слепок текущей версии

Нужен ILSpy CLI (`ilspycmd`, проверен 8.2.0.7535). Его ищут в
`RIMKIT_ILSPYCMD`, `~/.dotnet/tools/ilspycmd`, затем в `PATH`. Установить:

```sh
dotnet tool install -g ilspycmd --version 8.2.0.7535
```

**Выдели отдельную папку под слепок.** При обновлении RimKit заменяет
папку вывода целиком. По умолчанию это `decomp/` в репозитории. Если
задана `RIMKIT_DECOMP` или старая `RIMWORLD_DECOMP`, каталогом вывода
становится **родительская папка** указанного дерева C#. Проверь путь
заранее. Не используй папку с проектами или другими данными.

Для стандартной установки выполни команду ниже.

```sh
rimkit decomp
```

Она декомпилирует `Assembly-CSharp.dll` установленной игры в
`$RIMKIT_ROOT/decomp/Assembly-CSharp` и рядом пишет `assembly.sha256`,
`Version.txt` и `ilspy-version.txt`. Для другого расположения укажи
`rimkit decomp --output DIR`, затем задай `RIMKIT_DECOMP` до
`DIR/Assembly-CSharp`. В PowerShell используй
`$env:RIMKIT_DECOMP = "D:\RimKitSnapshot\Assembly-CSharp"`.

При совпадении SHA-256 и наличии контрольного файла старый слепок
используется повторно. `--force` пересоздаёт дерево. После обновления игры
проверь `rimkit doctor` и повтори декомпиляцию, если хеш изменился.

## Найти место для патча

1. Начни с точки входа. Например, `rimkit find Building_Door.PawnCanOpen`
   показывает `RimWorld.Building_Door` и сигнатуру `bool PawnCanOpen(Pawn p)`.
   Открой найденный файл и проследи, кто вызывает метод и при каких условиях.
2. Для приватных членов добавь `--all` к поиску по типу. Для вызовов
   используй поиск по тексту. Например,
   `rimkit find -s 'RespectsReservationsOf('` показывает вызовы и
   определения в `Verse.AI/ReservationManager.cs`. При большом числе
   совпадений ищи по конкретному файлу:
   `rg -n 'RespectsReservationsOf\(' "${RIMKIT_DECOMP:-$RIMKIT_ROOT/decomp/Assembly-CSharp}/Verse.AI/ReservationManager.cs"`.
   Там есть перегрузки с `Faction, Pawn` и `Pawn, Pawn`. Для Harmony
   указывай именно нужные типы аргументов.
   `rimkit find --signature` читает сигнатуры напрямую из PE-метаданных, включая
   приватные методы. Он показывает объявляющий тип и хеш DLL.
3. Если быстрый поиск ничего не дал, проверь путь к слепку, имя с
   пространством имён, уровень доступа и саму DLL. Для точечной проверки
   можно посмотреть сигнатуру и C# конкретного типа командами ниже. Если тип
   принадлежит стороннему моду, используй его фактически загружаемую
   сборку и соответствующие зависимости: у мода могут разойтись
   локальные исходники, XML и установленная DLL.
4. Сверь Def и применение патчей по XML. `rimkit find -d` и `rimkit find -t`
   ищут в Core, DLC и настроенных source packages. Для остальных модов открывай их
   `About.xml`, `LoadFolders.xml`, `Defs` и `Patches` из активной версии.
   Проверь патч через `rimkit check patch FILE`. Применение Harmony и поведение
   под полным набором модов проверяются отдельно при запуске.

```sh
assembly="$(rimkit env managed_dir)/Assembly-CSharp.dll"
rimkit find --signature "$assembly" Verse.AI.ReservationManager \
  RespectsReservationsOf --params Verse.Pawn Verse.Pawn
rimkit find --dll "$assembly" Verse.AI.ReservationManager RespectsReservationsOf
```

Без `--params` выводятся все одноимённые методы этого типа. Пустой
`--params` выбирает метод без аргументов. Для параметров по ссылке передай
модификатор и тип одним аргументом, например `'ref System.Int32'`.

Примеры команд и ограничения быстрого поиска собраны в
[инструкциях RimKit](../AGENTS.md).
