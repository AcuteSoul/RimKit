# План улучшений: универсальность RimKit

Сейчас RimKit хорошо работает на одной конкретной машине: Linux, Steam в
`~/.local/share/Steam`, .NET в `~/.dotnet`, ExtraMod в `Mods/extra`, OpenCode с
`qwen38-27b`. Ниже — что именно его привязывает и в каком порядке это
развязывать. Версия игры здесь вторична: основная проблема — допущения о
машине, наборе модов, клиенте и модели, разбросанные по коду.

## Где RimKit не универсален (факты из кода)

| Привязка | Где | Последствие |
|---|---|---|
| Пути вычисляются заново в каждом инструменте | `STEAMAPPS`/`GAME` в `rwprofile.py`, `rwcheck`, `rwfind`, `rwaccept.py`, `rimallow.py`, `rwstage.py`, `rimcode`, bench (≈12 мест) | Изменение раскладки = правка дюжины файлов; расхождения неизбежны |
| Только Linux | `RimWorldLinux_Data`, исполняемый `RimWorldLinux`, `pgrep -x RimWorldLinux`, `fcntl` (`rimapply.py`, `rwfind`, `rwtest`), `renameat2` через `ctypes` (`rwstage.py`), `rimcode` на `sh` | Windows не работает вовсе, macOS — частично |
| Только Steam | игра = `steamapps/common/RimWorld`, Workshop = `content/294100` | GOG, DRM-free и нестандартные установки не находятся |
| Harmony по ID Workshop | `rwcheck`: `workshop/content/294100/2009463077/1.6/...` | Harmony из `Mods/` или другой копии не виден `rwcheck cs` |
| ExtraMod вшит в ядро | `rwfind` (`CS_ROOTS`, `DEF_ROOTS`), `rwcheck --extra`, папка `Mods/extra/1.6` | Другие крупные моды-зависимости — граждане второго сорта; ExtraMod из Workshop не находится |
| Версия `1.6` — литерал | 66 вхождений в `bin/`, `--version {1.6}`, `"const": "1.6"` в MCP | Новая версия = поиск-замена по коду вместо данных профиля |
| Нет генератора reference lock | `rwbuild.py` требует `--references`, но создать lock нечем (только тесты) | Самый «правильный» путь сборки недоступен без ручного JSON с SHA-256 |
| Промпт workflow продублирован | `AGENTS.md`, `rimmod.md`, `rimcode patch`, `agent-workflow.md`, bench | Уже было расхождение (`rimtrace` без `.py`) |
| Только OpenCode + одна модель | `oc-home/`, `rimcode`, bench | Claude Code, Codex, Cursor и другие MCP-клиенты не описаны |
| Тяжёлый контекст | ~11K символов системного промпта + ~43 КБ схем 37 инструментов при 32K контекста | Маленькой модели остаётся мало места на работу |
| Личная установка в общих доках | `game-modding.md` §9, фикстуры с PWM/PrisonerDoorsAlways, шапка `AGENTS.md` | Новому пользователю непонятно, что общее, а что частное |
| Смесь CLI-имён | часть команд с `.py`, часть без | Корень ошибки с `rimtrace`/`rimplan`/`rimallow` |

## Этап 0 — сделано в этой ветке

- `bin/rwenv.py`: единый поиск `dotnet`/`ilspycmd` и `RIMKIT_SCRATCH`.
- OpenCode: `AGENTS.md` всегда в контексте, без `~/.claude`, без онлайн-каталога,
  `apply`/`rollback` скрыты от агента, промпт `patch` через stdin.
- Исправлены MCP `list_templates`/`test`, тайм-ауты, тесты на чистой машине.

## Этап 1 — один источник окружения (основа всего остального)

Цель: ни один инструмент не собирает пути сам.

1. Расширить `rwenv.py` до `Environment`:
   `RIMWORLD_GAME` (прямой путь к игре, приоритетнее Steam),
   `RIMWORLD_STEAMAPPS`, `RIMWORLD_WORKSHOP`, `RIMWORLD_DATA` (Config/Saves/Player.log),
   определение платформы и производные: `managed_dir`, `executable`,
   `process_name`, `log_dir`.
   - Linux: `RimWorldLinux_Data/Managed`, `RimWorldLinux`.
   - Windows: `RimWorldWin64_Data/Managed`, `RimWorldWin64.exe`,
     данные в `%USERPROFILE%/AppData/LocalLow/Ludeon Studios/...`.
   - macOS: `RimWorldMac.app/Contents/Resources/Data/Managed`,
     данные в `~/Library/Application Support/RimWorld/`.
2. Перевести на него `rwprofile.py`, `rwcheck`, `rwfind`, `rwlog`, `rwtest`,
   `rwaccept.py`, `rimallow.py`, `rwstage.py`, `rimcode`, bench.
3. Harmony и любые зависимости искать по `packageId` через активный профиль
   (`brrainz.harmony`), а не по номеру Workshop.
4. Команда `rimkit doctor`: Python/`lxml`/`rg`/.NET/ILSpy, найденная игра и её
   `Version.txt`, профиль, свежесть слепка декомпиляции (SHA-256 DLL),
   OpenCode и доступность `llama-server`. Вывод — тот же JSON-конверт.

Критерий готовности: `grep -rn 'steamapps\|RimWorldLinux\|\.dotnet' bin/`
находит только `rwenv.py`; все тесты зелёные; фикстуры тестов задают
раскладку через переменные, а не через `HOME`.

## Этап 2 — переносимость

1. Блокировки: обёртка в `rwenv` (`fcntl` на POSIX, `msvcrt.locking` на
   Windows) для `rimapply.py`, `rwfind`, `rwtest`.
2. Атомарная публикация в `rwstage.py`: `renameat2` где есть, иначе
   `os.replace` с каталогом-флагом.
3. `rimcode` переписать на Python (или добавить `rimcode.cmd`), чтобы он
   работал в Windows без `sh`.
4. CI (GitHub Actions): `python -m unittest` на Linux, Windows, macOS — игра
   не нужна, всё на фикстурах.

## Этап 3 — версии и моды как данные

1. `profiles/1.6.json`: версия, `TargetFramework` (`net472`), папка загрузки,
   обязательные DLL для lock, поддерживаемые Harmony/Pickle. Код читает
   профиль, а `--version` принимает любое значение, для которого есть файл.
   Новая версия игры = новый JSON + прогон тестов.
2. ExtraMod вынести из ядра в «пакеты источников»: список `packageId`, для которых
   `rwfind`/`rwcheck` добавляют `Source/`, `Defs/` и DLL из **активного
   профиля** (где бы мод ни лежал — `Mods/` или Workshop). ExtraMod становится
   записью по умолчанию, а не кодом; `--extra` → `--with-source author.extra`.
3. `rwbuild.py lock --profile MODSCONFIG --version 1.6 --output references.json`:
   генерация lock из реально выбранных DLL с SHA-256. Без этого
   детерминированная сборка остаётся теоретической.

## Этап 4 — агенты и модели

1. Единый источник workflow: короткий канонический список шагов в одном
   файле, из которого `rimmod.md` и промпт `rimcode patch` собираются
   (или на который ссылаются), плюс тест, что каждая команда в промптах
   существует и принимает указанные флаги (то, что в этот раз делалось руками).
2. Наборы MCP-инструментов: `RIMKIT_MCP_TOOLSET=lookup|work|full`.
   `lookup` (≈10 read-only) для маленьких моделей и вопросов «где/как»,
   `full` — для сильных моделей. Цель — схемы инструментов меньше 15 КБ в
   режиме `lookup`.
3. Лёгкий и строгий путь: для чтения и XML-патча в своём моде —
   trace → lookup → `rwcheck` → правка → `rwcheck`; полный цикл
   (allowlist, план, apply, receipt) — для C#, чужих файлов и игровых прогонов.
   Сейчас маленькая модель тратит контекст на 12 шагов даже для одной строки XML.
4. Другие клиенты: примеры `.mcp.json` для Claude Code, конфиг Codex/Cursor,
   `CLAUDE.md` → ссылка на `AGENTS.md`. `rimkit-mcp` уже стандартный stdio —
   нужна только документация и проверка рукопожатия.
5. Модель — параметр: `RIMKIT_MODEL`/`RIMKIT_LLM_URL` в `rimcode`, чтобы
   сменить модель или сервер без правки `opencode.json`.

## Этап 5 — вход для новых пользователей

1. `rimkit new MOD --package author.mod`: `About.xml`, `LoadFolders.xml`,
   `1.6/{Defs,Patches,Assemblies}`, `Source/*.csproj` (net472, ссылки
   `Private=false`), `AGENTS.md` мода и политика allowlist.
2. `rimkit decomp`: создание слепка ILSpy из `decompilation.md` одной командой
   с записью SHA-256 и `Version.txt`.
3. Единая точка входа `rimkit <команда>` (старые имена остаются алиасами) —
   убирает путаницу с `.py`.
4. `requirements.txt` (`lxml`) и инструкция установки одной командой.
5. Шаблоны: `HediffDef`+`HediffComp`, `JobDriver`/`WorkGiver`, переводы
   (`Keyed`, `DefInjected`), `PatchOperationConditional`/`MayRequire`,
   `ModExtension`; маршруты для всех шаблонов каталога.

## Этап 6 — документация

1. Канонический язык — один (предлагаю английский для `AGENTS.md`/промптов,
   которые читает модель, и русский для руководств человеку), с пометкой
   языка в указателе.
2. Разделить общее и частное: личные пути, моды и правила установки
   (`game-modding.md` §9, PWM/PrisonerDoorsAlways) — в `docs/local/`
   (или вне Git), общее руководство — без них.
3. Перепроверить `docs/templates.md` на реальной установке и записать
   receipt; добавить в CI статическую часть (компиляция на заглушках уже
   есть в `test_build_templates`).

## Порядок и оценка

| Этап | Ценность | Объём | Риск |
|---|---|---|---|
| 1. Единое окружение + `doctor` | высокая — основа для всего | средний | низкий, покрыт тестами |
| 3.3 Генератор lock | высокая — разблокирует `rwbuild.py` | малый | низкий |
| 4.2–4.3 Наборы инструментов, лёгкий путь | высокая для маленьких моделей | средний | средний (меняет промпты, нужен bench) |
| 2. Windows/macOS + CI | средняя | средний | средний (нужна проверка на живых ОС) |
| 3.1–3.2 Профили версий, пакеты источников | средняя | средний | средний |
| 5. `new`/`decomp`/единый CLI | средняя | средний | низкий |
| 4.1, 4.4–4.5, 6 | средняя | малый | низкий |

Рекомендуемый порядок: 1 → 3.3 → 4.2/4.3 (с замером на `bench/`) → 5.1 →
2 → 3.1/3.2 → остальное. После каждого этапа — `unittest`, bench на той же
модели для сравнения и, где затронут запуск игры, `rwtest` на реальной
установке.
