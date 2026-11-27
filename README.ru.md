# PageHand

English: [README.md](README.md)

[![CI](https://github.com/Mawyxx/pagehand/actions/workflows/ci.yml/badge.svg)](https://github.com/Mawyxx/pagehand/actions/workflows/ci.yml)

PageHand это локальный браузерный runtime для AI-агентов. Он запускает Chromium, отдаёт его по Model Context Protocol и даёт агенту текстовую модель страницы со стабильными id элементов, управление сетью, сохраняемые профили и карантин для скачанных файлов.

Сервер написан на Python и Playwright, не вызывает LLM и не отправляет данные страницы в облако. Агент это MCP-клиент. PageHand это браузер, которым он управляет.

Статус на 27 ноября 2026: сетевой слой M4 и downloads M5 закрыты. Реализовано 24 инструмента. Локальный strict-гейт выходит с кодом 0: 106 passed, 0 failed, 33 skipped, 139 registered. В полном наборе 2 146 проходящих тестов и 15 пропущенных. Critical coverage: 126 из 126 файлов, 100% строк и ветвей. GitHub Actions проходит на `main`: `check`, `windows-secure-file` и `flaky` зелёные в [run 45932125226](https://github.com/Mawyxx/pagehand/actions/runs/45932125226).

## Зачем нужен PageHand

Браузер это визуальная программа, а агент работает с текстом. Скриншоты и координаты пикселей дорогие, медленные и ломаются при сдвиге вёрстки. PageHand превращает живую страницу в типизированный документ: видимый текст, интерактивные элементы, формы и стабильные id. Агент читает эту модель и действует по id. В той же сессии живут сетевой журнал, профиль и скачанные файлы, поэтому не нужно собирать контекст из отдельного скрапера.

PageHand работает на машине, которой принадлежит профиль браузера. Cookies, local storage, IndexedDB, клиентские сертификаты и скачанные файлы остаются там. Облачного браузера и канала телеметрии нет.

## Что умеет агент

- Открыть сессию, перейти на страницу и прочитать её как текст, outline, accessibility tree, формы или компактный snapshot.
- Кликать, заполнять поля, выбирать значения, ставить галочки, наводить курсор, прокручивать, нажимать клавиши и отправлять формы через `page_act` или семантический `page_invoke`.
- Ждать селектор, текст, URL, ответ, network idle, изменение DOM, состояние готовности или скачивание без sleep.
- Извлекать таблицы, списки, grid, формы и целые страницы по схеме, собирать страницы с дедупликацией и лимитами.
- Вести длинные задачи и jobs с журналом, checkpoint и resume.
- Смотреть HTTP, WebSocket и Server-Sent Events через `page_net`.
- Блокировать, подменять, перенаправлять запросы, добавлять заголовки и задержки через `page_route`.
- Отправлять и закрывать WebSocket-кадры через routed browser socket, читать captured SSE events.
- Настраивать proxy, mTLS client certificate и origin-scoped Basic auth через `page_transport`.
- Перечислять, сохранять, удалять и проверять браузерные скачивания через `page_capture`.
- Хранить профили, cookies, web storage, IndexedDB, caches, checkpoints и secret handles между сессиями.
- Смотреть health, console errors, history, timeline, metrics и состояние записи сети через `page_meta`.

## Чем PageHand не является

PageHand не облачный браузер, не scraping API и не raw HTTP client. Он управляет браузером и его сетевым стеком. Он не скачивает URL по команде агента, не запускает JavaScript из shell, не открывает скачанные файлы и не отправляет захваченные данные наружу.

Часть инструментов из исходного дизайна на 30 инструментов сознательно отсутствует: trace и video, screenshots и PDF, permissions, dialogs, source dump, scenario recording, реестр extraction-схем, JavaScript eval, corporate SSO, multi-tab recovery и native handoff console. Профиль `full` честно сообщает 24 из 30 реализованных, а статус остаётся UNMET, а не переименовывается в complete.

## Быстрый старт

Нужны Python 3.12, Chromium, установленный через Playwright, и MCP-клиент.

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
playwright install chromium
PAGEHAND_TOOLSET=capture pagehand-mcp
```

Windows PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
playwright install chromium
$env:PAGEHAND_TOOLSET = "capture"
pagehand-mcp
```

Минимальная запись для MCP-клиента:

```json
{
  "mcpServers": {
    "pagehand": {
      "command": "pagehand-mcp",
      "env": {
        "PAGEHAND_TOOLSET": "capture"
      }
    }
  }
}
```

`PAGEHAND_TOOLSET` выбирает профиль. `core` включён по умолчанию. `state` добавляет профили и storage. `network` добавляет HTTP, routes, streams и transport. `capture` добавляет downloads. `full` показывает все реализованные инструменты, сейчас 24.

Для разовой проверки здоровья есть `pagehand-health`.

Агенту стоит начать с `docs/AGENT-GUIDE.md` и `skills/pagehand/SKILL.md`. `llms.txt` это короткий индекс для модели, которой нужна карта проекта без чтения всех документов.

## Инструменты

| Профиль | Инструментов | Статус |
|---|---|---|
| `core` | 16 | реализовано |
| `state` | 19 | реализовано |
| `network` | 23 | реализовано |
| `capture` | 24 из 26 target | реализовано, только downloads |
| `full` | 24 из 30 target | UNMET, шесть инструментов исключены сознательно |

Четыре группы:

| Группа | Инструменты |
|---|---|
| lifecycle и чтение | `page_session`, `page_tabs`, `page_handoff`, `page_nav`, `page_read`, `page_meta`, `page_capabilities` |
| действия и extraction | `page_act`, `page_invoke`, `page_wait_for`, `page_extract`, `page_task`, `page_foreach`, `page_collect`, `page_job`, `page_reconcile` |
| состояние | `page_profile`, `page_storage`, `page_secret` |
| сеть и файлы | `page_net`, `page_route`, `page_ws`, `page_transport`, `page_capture` |

Машиночитаемый контракт лежит в `openapi/mcp-tools.yaml`. Профили, алиасы и счётчики описаны в `docs/TOOLSETS.md`.

## Downloads

`page_capture` отвечает за четыре действия:

| Действие | Назначение |
|---|---|
| `downloads` | Показать записи скачиваний живой сессии: состояние, размер, хеш, URL, постранично. |
| `download_save` | Опубликовать завершённое скачивание в jail сессии и вернуть путь, размер и SHA-256. |
| `download_delete` | Удалить один опубликованный файл или все опубликованные файлы профиля. |
| `download_policy` | Показать лимиты, квоту, использование, retention, режим staging и диагностику. |

`page_wait_for(condition="download")` ждёт терминальную запись без polling.

Скачивание может прийти из `Content-Disposition: attachment`, прямого перехода на файл, `blob:` или `data:` URL, созданного скриптом страницы, JS-generated файла, повторных или параллельных ссылок, popup. Принимается любое расширение. PageHand не открывает, не исполняет, не загружает и не сканирует файл.

Jail находится в `runtime/downloads/<profile_key>/<session_id>/`. Опубликованные листья получают POSIX `0600` или проверенный Windows protected DACL. Лимиты по умолчанию: 1 GiB на файл, 100 файлов на сессию, квота профиля 4 GiB, retention 7 дней, staging TTL 24 часа. Сохранение идёт через temp-лист, один проход хеша, атомарную замену и read-back. Отключённая политика запрещает скачивание на уровне движка до создания записи.

## Архитектура

```text
MCP client
    |
    v
interfaces/mcp        strict tool arguments, toolset gate, envelopes
    |
    v
application           sessions, reads, actions, extraction, network, downloads
    |
    v
domain                page model, ids, FSM, bounds, download names and states
    |
    v
ports                 browser, recorder, streams, downloads, files, clock, ids
    |
    v
adapters              Playwright, filesystem, SQLite, crypto, OS ACL
```

Конкретные адаптеры собирает один composition root. В domain нет импортов filesystem и Playwright. Один network recorder используют `page_net`, events, waits и `page_route`. Download bridge передаёт события одному сервису, а сервис владеет журналом записей, публикацией и audit. Secure-file слой владеет POSIX-режимами и Windows DACL, включая read-back, который подтверждает результат.

## Безопасность

PageHand это локальная программа с локальным профилем. Границы доверия: MCP-клиент, страница браузера и filesystem jail.

- Каждый вызов инструмента привязан к живой сессии. Id ресурса из другой сессии возвращает тот же not-found, что и отсутствующий id.
- Сетевые инструменты возвращают полные значения для агента: headers, bodies, frame payloads. Логи, audit, traces и evidence хранят только ids, состояния, размеры и redacted URLs.
- Пути скачиваний разрешаются внутри профильного jail. Абсолютные пути, `..`, symlinked parents, Windows junctions, reparse points и non-regular targets отклоняются.
- Опубликованный файл проверяется после записи. Провал проверки удаляет target и возвращает именованную ошибку.
- Скачанные файлы не открываются, не исполняются, не загружаются и не передаются в shell. Расширение не является решением о безопасности.
- Профили удаляются явно. Retention и `download_delete` удаляют байты по запросу.
- Секреты приходят из окружения, OS keyring или encrypted secret store. Они не попадают в логи и evidence.

Подробная модель угроз лежит в `docs/SECURITY-M4.md`, `design/SECURITY-DOWNLOADS.md` и `docs/THREAT-MODEL.md`.

## Проверка

Локальный гейт это источник истины для этого checkout:

```bash
ruff check src tests scripts
ruff format --check src tests scripts
mypy src scripts
python -m pytest -q -o addopts=
python -m scripts.prime_check --strict
```

Текущий результат:

- `prime_check --strict`: exit 0, 106 passed, 0 failed, 33 skipped, 139 registered.
- Полный набор: 2 145 passed, 15 skipped, 2 160 collected.
- Critical coverage: 126 из 126 файлов, 100% строк и ветвей, floor 126.
- Flaky detector: 10 отдельных процессов, 10 разных `(pid, seed)`, без timeout.
- Real browser smoke: WebSocket, SSE и download attachment проходят на этой машине.

Windows DACL job и GitHub Actions в этом workspace ещё не дали зелёный результат. Считать их неподтверждёнными, пока не записан успешный run. `full=30` остаётся UNMET по решению о scope.

## Структура репозитория

| Путь | Содержимое |
|---|---|
| `src/pagehand/` | runtime: domain, application, ports, adapters, MCP interfaces, composition |
| `tests/` | unit, contract, integration, security, fixtures и fakes |
| `design/` | архитектура, security и frozen TDD locks для M2-M5 |
| `docs/` | API-контракты, network, capture, toolsets, runbooks, ADRs, reasoning, reviews |
| `openapi/` | машиночитаемый контракт MCP-инструментов |
| `scripts/prime_check.py` | checker и запуск гейтов |
| `reports/` | evidence, strict-прогоны, flaky-отчёты и milestone sign-off |
| `prime_check.config.yaml` | scopes, лимиты, гейты, flaky-профили, critical floor |

## Разработка

Установи dev-зависимости и запусти проверки выше. Checker здесь не формальность. Каждый гейт связан с законом из `Mawyxx Prime V7.0.md`, а красный гейт блокирует merge.

```bash
python -m scripts.prime_check --list
python -m scripts.prime_check --only <gate>
PAGEHAND_FLAKY_PROFILE=nightly python -m scripts.prime_check --only flaky-detector
```

Изменения идут по design-first правилам репозитория. Новое поведение начинается с locked-теста в `design/TDD-LOCK-<task>.md`. Trade-off получает ADR в `docs/adr/`. Для PRIME+ изменения добавляются reasoning-заметка в `docs/reasoning/` и adversarial review в `docs/reviews/`. Тесты не ослабляются ради зелёного гейта, а evidence обновляется из измеренного прогона.

Текущая работа по downloads описана в `design/ARCH-DOWNLOADS.md`, `design/SECURITY-DOWNLOADS.md`, `design/TDD-LOCK-DOWNLOADS.md` и `docs/API-DOWNLOADS.md`.

## Документация

Начать стоит с `docs/README.md`. Чаще всего нужны:

- `docs/API-M2.md`, `docs/API-M3.md`, `docs/API-M4.md` и `docs/API-DOWNLOADS.md` для контрактов инструментов.
- `docs/NETWORK.md` для записей, routes, streams и transport.
- `docs/CAPTURE.md` для downloads и границ capture.
- `docs/TOOLSETS.md` для профилей и алиасов.
- `docs/RUNBOOK-M4.md` и `docs/RUNBOOK-M5.md` для health, rollback и incident steps.
- `docs/ROADMAP-M4-DOWNLOADS.md` для текущего статуса и оставшейся операционной работы.
- `docs/AGENT-GUIDE.md` для цикла агента, downloads, network и кодов ошибок.
- `skills/pagehand/SKILL.md` для компактного skill агента.
- `llms.txt` для короткого индекса проекта.
- `docs/adr/` для решений, включая ADR 0072 про downloads.

## Ограничения и следующие шаги

Согласованный feature scope закрыт. Оставшаяся работа операционная.

- Запустить GitHub Actions, включая `windows-secure-file`, и записать URL прогонов. Локальный зелёный результат не доказывает CI.
- Решить, остаётся ли `full=30` в UNMET или отменяется отдельным scope ADR. Не переименовывать статус молча.
- Опциональное усиление: truncated-проход `download_delete(all=true)` сообщает `remaining`, но делает второй обход профиля; реальный Windows symlink проверяется на Ubuntu CI; pre-save тело ephemeral-контекста лежит в OS temp вне jail и квоты.
- В этой версии нет per-profile download policy, antivirus или CDR pipeline и pre-write CDP byte cap.
- `gitleaks-history` и `mutation-critical` пропущены с ADR и sunset на M8. Для `coverage-diff` и `blast-radius` в этом checkout нет git baseline.

## Лицензия

MIT. См. `LICENSE`.

## Участие и безопасность

Перед pull request прочитай `CONTRIBUTING.md`, перед сообщением об уязвимости `SECURITY.md`. Не открывай публичный issue при подозрении на утечку секрета или выход из браузера.
