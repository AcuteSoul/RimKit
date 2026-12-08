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

## Не исправлено (рекомендации)

1. `rwcheck` и `rwfind` жёстко используют `~/.dotnet/dotnet` и
   `~/.dotnet/tools/ilspycmd`. Стоит брать `dotnet`/`ilspycmd` из `PATH` или
   переменной, как это уже делает `rwbuild.py --dotnet`.
2. MCP разрешает только корни `/tmp/opencode/rimkit-a4-a6`, `-a8-a9`,
   `-a7-*` и `$XDG_CACHE_HOME/rimkit`; имена этапов разработки (A4–A9)
   стоит заменить одной настраиваемой переменной.
3. Бюджет контекста: при 32K у `qwen38-27b` около 11K символов системного
   промпта и ~44 КБ схем 39 инструментов уходят до первого шага.
   `rimkit_rimkit_apply`/`rollback` модель вызвать не может (нужен токен
   хоста) — их можно скрыть у агента `rimmod` через `tools` в frontmatter.
4. `opencode run` (upstream) сам оборачивает многословный аргумент в кавычки
   и экранирует внутренние `"` — промпт `rimcode patch` приходит модели как
   `"Task: …"`. На работу не влияет; при желании можно передавать промпт
   через stdin.
5. `bench/README.md` использует модель `llama/qwen35-4b`, которой нет в
   `opencode.json`; её нужно объявить через `OPENCODE_CONFIG_CONTENT`.
6. `docs/rimkit-local-model-tools.md` — историческая заметка из памяти
   Claude (frontmatter, `~/rimkit`, `~/ref/`); кандидат на удаление.
7. Документация на двух языках (EN: README, AGENTS, workflow, MCP; RU:
   modding, decompilation, acceptance, bench).
8. `docs/templates.md` утверждает, что девять проверок проходят; без игры
   и .NET это здесь не перепроверялось.

## Как воспроизвести

```sh
python3 -m unittest discover -s tests          # 157 тестов, без игры
bin/rimcode mcp list                           # rimkit connected
bin/rimcode agent list                         # rimmod (primary)
```
