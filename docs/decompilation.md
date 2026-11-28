# Декомпиляция RimWorld и поиск API

`Assembly-CSharp.dll` из установленной игры — исходная точка для проверки
типов, сигнатур и ванильного поведения. ILSpy восстанавливает читаемый C#.
Храни этот слепок вне Git. Моды компилируются против игровых DLL из
`RimWorldLinux_Data/Managed`, а определения сверяются с XML в `Data` и
установленных модах.

## Получить слепок текущей версии

На этой машине ILSpy CLI 8.2.0.7535 стоит в `~/.dotnet/tools/ilspycmd`. Если
его ещё нет и SDK установлен в `~/.dotnet`, проверенную версию можно
установить так:

```sh
"$HOME/.dotnet/dotnet" tool install ilspycmd --tool-path "$HOME/.dotnet/tools" --version 8.2.0.7535
```

Из корня репозитория в оболочке, из которой будешь запускать агента или
`rwfind`:

```sh
steamapps="${RIMWORLD_STEAMAPPS:-$HOME/.local/share/Steam/steamapps}"
game="$steamapps/common/RimWorld"
managed="$game/RimWorldLinux_Data/Managed"
assembly="$managed/Assembly-CSharp.dll"
cache="$HOME/.cache/rimkit/decomp"

ilspy() {
  DOTNET_ROOT="$HOME/.dotnet" DOTNET_ROLL_FORWARD=Major \
    "$HOME/.dotnet/tools/ilspycmd" --disable-updatecheck "$@"
}

if mkdir -p "$cache" &&
  snapshot="$(mktemp -d "$cache/rimworld.XXXXXXXX")" &&
  ilspy -r "$managed" -p -o "$snapshot/Assembly-CSharp" "$assembly" &&
  test -s "$snapshot/Assembly-CSharp/Verse/Pawn.cs" &&
  sha256sum "$assembly" > "$snapshot/assembly.sha256" &&
  tr -d '\r' < "$game/Version.txt" > "$snapshot/Version.txt" &&
  ilspy --version > "$snapshot/ilspy-version.txt"
then
  export RIMWORLD_DECOMP="$snapshot/Assembly-CSharp"
  printf 'RIMWORLD_DECOMP=%s\n' "$RIMWORLD_DECOMP"
  bin/rwfind Building_Door.PawnCanOpen
else
  printf 'Не удалось создать слепок для %s\n' "$assembly" >&2
fi
```

`DOTNET_ROLL_FORWARD=Major` позволяет проверенному ILSpy работать с
установленным более новым .NET. Этот параметр применяется к ILSpy.
`-r` указывает, где искать зависимости сборки. Для повторного
использования слепка экспортируй показанный `RIMWORLD_DECOMP`.
После обновления игры выполни
`sha256sum -c "$RIMWORLD_DECOMP/../assembly.sha256"`. Если хеш изменился
или отметки о происхождении нет, создай свежий слепок. Новый запуск
команды пишет в отдельный каталог, поэтому старое дерево и ссылка
`rimkit/decomp` остаются доступны. Текущая DLL с `Version.txt`
`1.6.4871 rev598` дала **9 213 файлов C#**. При проверке 22 ноября 2026
года все эти файлы совпали с прежним деревом побайтово.

## Найти место для патча

1. Начни с точки входа. Например, `bin/rwfind Building_Door.PawnCanOpen`
   показывает `RimWorld.Building_Door` и сигнатуру `bool PawnCanOpen(Pawn p)`.
   Открой найденный файл и проследи, кто вызывает метод и при каких условиях.
2. Для приватных членов используй поиск по тексту. Например,
   `bin/rwfind -s 'RespectsReservationsOf('` показывает вызовы и
   определения в `Verse.AI/ReservationManager.cs`. При большом числе
   совпадений ищи по конкретному файлу:
   `rg -n 'RespectsReservationsOf\(' "$RIMWORLD_DECOMP/Verse.AI/ReservationManager.cs"`.
   Там есть перегрузки с `Faction, Pawn` и `Pawn, Pawn`. Для Harmony
   указывай именно нужные типы аргументов.
   `rwfind --signature` читает сигнатуры напрямую из PE-метаданных, включая
   приватные методы. Он показывает объявляющий тип и хеш DLL.
3. Если быстрый поиск ничего не дал, проверь путь к слепку, имя с
   пространством имён, уровень доступа и саму DLL. Для точечной проверки
   можно посмотреть C# и IL конкретного типа командами ниже. Если тип
   принадлежит стороннему моду, используй его фактически загружаемую
   сборку и соответствующие зависимости. Например, у ExtraMod могут
   разойтись локальные исходники, XML и установленная DLL.
4. Сверь Def и применение патчей по XML. `rwfind -d` и `rwfind -t`
   ищут в Core, DLC и ExtraMod. Для остальных модов открывай их
   `About.xml`, `LoadFolders.xml`, `Defs` и `Patches` из активной версии.
   Проверь сигнатуру с `rwcheck`. Применение Harmony и поведение
   под полным набором модов проверяются отдельно при запуске.

```sh
bin/rwfind --signature "$assembly" Verse.AI.ReservationManager \
  RespectsReservationsOf --params Verse.Pawn Verse.Pawn
ilspy -r "$managed" -t Verse.AI.ReservationManager "$assembly"
ilspy -r "$managed" -il -t Verse.AI.ReservationManager "$assembly"
```

Без `--params` выводятся все одноимённые методы этого типа. Пустой
`--params` выбирает метод без аргументов. Для параметров по ссылке передай
модификатор и тип одним аргументом, например `'ref System.Int32'`.

Примеры команд и ограничения быстрого поиска собраны в
[инструкциях RimKit](../AGENTS.md).
