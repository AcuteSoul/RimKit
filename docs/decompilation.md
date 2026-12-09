# Декомпиляция RimWorld и поиск API

`Assembly-CSharp.dll` из установленной игры — исходная точка для проверки
типов, сигнатур и ванильного поведения. ILSpy восстанавливает читаемый C#.
Храни этот слепок вне Git. Моды компилируются против игровых DLL из
`RimWorldLinux_Data/Managed`, а определения сверяются с XML в `Data` и
установленных модах.

## Получить слепок текущей версии

Нужен ILSpy CLI (`ilspycmd`, проверен 8.2.0.7535). Его ищут в
`RIMKIT_ILSPYCMD`, `~/.dotnet/tools/ilspycmd`, затем в `PATH`. Установить:

```sh
dotnet tool install -g ilspycmd --version 8.2.0.7535
```

Слепок делается одной командой:

```sh
rimkit decomp
```

Она декомпилирует `Assembly-CSharp.dll` установленной игры в
`$RIMKIT_ROOT/decomp/Assembly-CSharp` и рядом пишет `assembly.sha256`,
`Version.txt` и `ilspy-version.txt`. Эту папку все инструменты читают без
настройки. Другая папка: `rimkit decomp --output DIR`, тогда команда
напечатает строку `export RIMKIT_DECOMP=…` (старое имя `RIMWORLD_DECOMP`
тоже читается).

Если слепок уже сделан из той же DLL (совпадает SHA-256), команда его не
трогает; `--force` пересоздаёт. Новое дерево собирается рядом и заменяет
старое только целиком, поэтому прерванный запуск не портит рабочий слепок.
После обновления игры `rimkit doctor` покажет, что слепок устарел, и
достаточно снова запустить `rimkit decomp`. Текущая DLL с `Version.txt`
`1.6.4871 rev598` даёт около 9 200 файлов C#.

## Найти место для патча

1. Начни с точки входа. Например, `rimkit find Building_Door.PawnCanOpen`
   показывает `RimWorld.Building_Door` и сигнатуру `bool PawnCanOpen(Pawn p)`.
   Открой найденный файл и проследи, кто вызывает метод и при каких условиях.
2. Для приватных членов используй поиск по тексту. Например,
   `rimkit find -s 'RespectsReservationsOf('` показывает вызовы и
   определения в `Verse.AI/ReservationManager.cs`. При большом числе
   совпадений ищи по конкретному файлу:
   `rg -n 'RespectsReservationsOf\(' "$RIMKIT_DECOMP/Verse.AI/ReservationManager.cs"`.
   Там есть перегрузки с `Faction, Pawn` и `Pawn, Pawn`. Для Harmony
   указывай именно нужные типы аргументов.
   `rimkit find --signature` читает сигнатуры напрямую из PE-метаданных, включая
   приватные методы. Он показывает объявляющий тип и хеш DLL.
3. Если быстрый поиск ничего не дал, проверь путь к слепку, имя с
   пространством имён, уровень доступа и саму DLL. Для точечной проверки
   можно посмотреть C# и IL конкретного типа командами ниже. Если тип
   принадлежит стороннему моду, используй его фактически загружаемую
   сборку и соответствующие зависимости: у мода могут разойтись
   локальные исходники, XML и установленная DLL.
4. Сверь Def и применение патчей по XML. `rimkit find -d` и `rimkit find -t`
   ищут в Core, DLC и настроенных source packages. Для остальных модов открывай их
   `About.xml`, `LoadFolders.xml`, `Defs` и `Patches` из активной версии.
   Проверь сигнатуру с `rimkit check`. Применение Harmony и поведение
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
