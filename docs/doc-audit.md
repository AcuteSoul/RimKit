# Аудит документации и промптов (декабрь 2026)

Проверены `README.md`, `AGENTS.md`, `docs/*.md`, `acceptance/README.md`,
`bench/README.md`, конфигурация OpenCode (`oc-home/opencode/`) и промпты
`rimmod` и `rimcode patch`. Каждая команда из промптов запущена против кода
ветки; OpenCode 1.19.6 запущен с заглушкой OpenAI-совместимого сервера,
чтобы увидеть фактический системный промпт, список инструментов и вызовы
MCP/bash. Игра, ExtraMod, Pickle, .NET и реальная модель в проверке не
участвовали.

## Исправлено

| Где | Проблема | Исправление |
|---|---|---|
| `AGENTS.md`, `agents/rimmod.md` | Команды `rimtrace`, `rimplan`, `rimallow` без `.py` не существуют — первый шаг обязательного цикла падал с `command not found` | Имена заменены на `rimtrace.py`, `rimplan.py`, `rimallow.py`; указан `rimcode trace` |
| `opencode.json` | При запуске из папки мода `AGENTS.md` (жёсткие правила) не попадал в контекст модели | Добавлено `"instructions": ["{env:RIMKIT_ROOT}/AGENTS.md"]`; проверено: правила загружаются ровно один раз и внутри, и вне репозитория |
| `AGENTS.md`, `rimmod.md` | Относительные пути `docs/…` неверны, когда рабочая папка — мод | Пути привязаны к `$RIMKIT_ROOT` |
| `bin/rimcode` | OpenCode подмешивал скиллы/промпты из `~/.claude` в контекст локальной модели (системный промпт 24,7K символов вместо 11,3K); без сети старт ждал каталог моделей | По умолчанию `OPENCODE_DISABLE_CLAUDE_CODE=1` и `OPENCODE_DISABLE_MODELS_FETCH=1`, переопределяются окружением |
| `rimkit.list_templates` (MCP) | Не принимал `--references`/`--mods-config`, поэтому всегда завершался ошибкой; при этом статус был `found`, а причина терялась (stderr) | Добавлены аргументы `references`, `mods_config`, `set`; ошибка CLI без JSON теперь `tool_failure`/`invalid_input` с текстом в `warnings` |
| `rimkit.test` (MCP) | `rwtest` вызывался без `--json` → результат всегда `unchecked` | Добавлен `--json` |
| `rimkit.test`/`rimkit.accept` (MCP) | Тайм-аут подпроцесса 120 с короче игрового прогона (`--max` 240 по умолчанию) | Тайм-аут = `max` + `idle` + 120 с; `build` — 600 с |
| `bin/rimkit-index.py` | `index_build` со сборками падал на чистой машине: каталог `/tmp/opencode/rimkit-a7-complete` не создавался | Каталог создаётся |
| `tests/` | 8 тестов падали на чистой машине по той же причине | `setUpModule` создаёт каталоги; добавлен тест для `list_templates` |
| `docs/setup.md` | «Только стандартная библиотека Python» — неверно: нужен `lxml`, `rg`, .NET по фиксированному пути; неверный путь `ModsConfig.xml` | Таблица зависимостей, раздел OpenCode, правильные пути |
| `docs/troubleshooting.md` | Путь `RimWorldWin64_Data` при Linux-профиле; личный путь автора | `RimWorldLinux_Data`, `$PWD`; добавлены частые сбои OpenCode/MCP |
| `docs/mcp.md`, `docs/game-modding.md` | Личные пути `/home/acutesoul/…`; битая ссылка `../mods/AnomalyCompat/` | `~`/переменные; ссылка заменена пояснением |
| `docs/mcp-tools.md` | Заголовок `# A7…` приклеен к блоку кода; новые аргументы не описаны | `##`-заголовок, описаны аргументы и тайм-ауты |
| `README.md` | Дубли разделов, нет зависимостей, переменных и справочника команд | Переписан |

## Рекомендации: статус

| # | Рекомендация | Статус |
|---|---|---|
| 1 | `dotnet`/`ilspycmd` не только из `~/.dotnet` | Сделано: `bin/rwenv.py` — `RIMKIT_DOTNET`/`RIMKIT_ILSPYCMD`, затем `~/.dotnet`, затем `PATH`; используют `rwcheck`, `rwfind`, `rwpeindex.py`, `rwbuild.py`, `bench/bench.py` |
| 2 | Scratch-корни A4–A9 → одна переменная | Сделано: `RIMKIT_SCRATCH` (по умолчанию `/tmp/opencode/rimkit`) в MCP-allowlist и `rimkit-index.py`; старые корни оставлены для совместимости |
| 3 | Скрыть MCP `apply`/`rollback` от `rimmod` | Сделано: `permission: deny` в frontmatter; проверено — модель видит 37 инструментов вместо 39 |
| 4 | Кавычки в промпте `rimcode patch` | Сделано: промпт идёт через stdin и приходит модели без экранирования; bench закрывает stdin у `opencode` (без этого `opencode run` ждёт EOF) |
| 5 | Модель `qwen35-4b` в bench не объявлена | Сделано: пример на `llama/qwen38-27b`, описано, как объявить другую |
| 6 | Историческая заметка `docs/rimkit-local-model-tools.md` | Удалена |
| 7 | Два языка документации | Перенесено в [план доводки](improvement-plan.md), этап 7 |
| 8 | Перепроверить `docs/templates.md` | Не сделано: нужны игра и .NET; план, этап 7.5 |

Тесты: `tests/test_env.py` (порядок поиска, `RIMKIT_SCRATCH` в MCP);
всего 163 теста, 1 пропущен.

## Как воспроизвести

```sh
python3 -m unittest discover -s tests          # 163 теста, без игры
bin/rimcode mcp list                           # rimkit connected
bin/rimcode agent list                         # rimmod (primary)
```
