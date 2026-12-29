# evals — оценка reqgraph

Входной слой проекта: зависит от `reqgraph`, сам `reqgraph` отсюда ничего не импортирует.

## Probe — мини-экзамен для моделей (T-006)

20 заданий в 4 блоках по 5 (`probe/cases.yaml`): извлечь требования из фрагмента интервью, описать процесс графом, переписать требование по ISO 29148, задать уточняющий вопрос. Оценки детерминированные, без LLM (`reqgraph_evals/scoring.py`); LLM-судья для переписанных требований — только с флагом `--judge`, отдельной колонкой.

```bash
uv run reqgraph-evals probe --models groq/openai/gpt-oss-120b,gemini/gemini-3.5-flash-lite --repeat 3
uv run reqgraph-evals rescore evals/reports/probe-YYYY-MM-DD.csv   # пересчёт оценок по сохранённым ответам
```

Отчёт: `reports/probe-YYYY-MM-DD[-tag].csv` — строка на задачу и повтор (модель, провайдер, температура, seed, хэш промпта, версия пакета, токены, $ факт и по прайсу, латентность, оценки, ответ модели) и `.md` со сводкой. Числа в документах — только из этих CSV.

Ограничения: сопоставление требований с эталоном — по основам слов (5 первых букв), проверки процесса и размытых слов временные — до настоящих проверок SCH/SND (T-106) и ISO (T-107); probe повторяется с ними в T-601. Задания не пересекаются с 15 сценариями диплома (T-303).

## Сценарии (T-303)

15 сценариев — `scenarios/` (формат, домены и печать test-сценариев — в [scenarios/README.md](scenarios/README.md)):

```bash
uv run reqgraph-evals scenarios          # проверка формата и протокола; код 1 при проблемах или нарушенной печати
uv run reqgraph-evals scenarios --seal   # переписать печать test-сценариев — только после проверки автором
```

## Типовые требования в настоящих документах — набор PURE (T-308)

Свой подсчёт доли типовых требований по правилу [scenarios/README.md](scenarios/README.md) на документах набора PURE (Ferrari, Spagnolo, Gnesi, RE 2017). Документы в репозиторий не попадают: их скачивают в свою папку. Правило отбора документов и выборки — в docs/backlog.md (T-308), итог — в docs/journal.md (18.11).

```bash
uv run reqgraph-evals pure sample <папка PURE> --docs "0000 - cctns,2001 - npac,..." --out labels.csv   # по 15 случайных требований из документа, seed 42; в CSV нет текста требований
uv run reqgraph-evals pure show labels.csv <папка PURE>      # тексты выборки — только в терминал, для разметки
uv run reqgraph-evals pure report evals/reports/labels/pure-groups-2026-11-18.csv   # доля типовых с интервалом Уилсона, по документам и видам
uv run reqgraph-evals pure check evals/reports/labels/pure-groups-2026-11-18.csv <папка PURE>   # вторая разметка 20%, метки Claude скрыты; каппа Коэна
```

Нужны внешние программы `pdftotext` (poppler) и `soffice` (LibreOffice); без них команда сообщает, что текст не извлечь.

## Страницы разметки вместо терминала (T-608, T-609, T-613, T-308)

Ручная разметка идёт на странице: одна карточка за раз, ответ кнопкой или клавишей, ответы сохраняются сами. Страница — копия пакета: вердиктов судьи, методов и ключей на ней нет. На странице в Claude ответы лежат в документе самого разметчика (`answers/<его id>`), другой разметчик их не видит; файл собирает Claude. Страница, открытая из файла, хранит ответы в браузере и отдаёт тот же CSV кнопкой «Скачать файл». Протоколы не меняются: меняется только способ ввода, файл — тот же, что читают команды подсчёта.

```bash
uv run reqgraph-evals page judge evals/validity/judge        # T-608: page.html в пакете; файл labels-<имя>.csv для judge-check agree
uv run reqgraph-evals page judge evals/validity/judge-full   # T-608, полный список: уровень и номера совпавших требований галочками
uv run reqgraph-evals page extra                              # T-609 (отменена 27.12): слепой лист simvalid sheet; файл extra-<имя>.csv для simvalid extra
uv run reqgraph-evals page groups-apply groups-<имя>.csv      # T-308: ответы страницы групп в hidden.yaml, печатает только числа (группы в test не размечаются, решение автора 27.12)
```

Страницу групп для закрытых test-сценариев собирает только задача GitHub Actions `labelling-pages` (запуск вручную): страница приходит артефактом запуска, в лог ничего не печатается, тексты видит один автор. Страница T-613 (`validity/models/package.html`) сохраняет оценки так же.

## Верен ли процесс разговору — оценка двумя людьми (T-613)

Протокол и правило решения — `evals/validity/models-protocol.md` (записаны до оценки). LLM в этих шагах не участвует.

```
uv run reqgraph-evals blind build --runs evals/runs/matrix/<запуск>   # пакет из прогонов M1 и B2: package.md, package.html, ratings-template.csv; ключ и число пустых процессов — в .key.csv и .sample.json (не открывать до конца оценки)
uv run reqgraph-evals blind check ratings-<имя>.csv                     # оценщик проверяет свой файл: все коды, оценки 0/1/2/н/п, пустые клетки
uv run reqgraph-evals blind agree ratings-a.csv ratings-b.csv           # согласие без ключа: каппа с интервалом, по пунктам, исключённые пункты
uv run reqgraph-evals blind compare ratings-a.csv ratings-b.csv         # после сдачи обеих оценок: открывает ключ, разница M1 − B2 с интервалом
```

`package.html` открывается в браузере без сети: оценки сохраняются в браузере, кнопка скачивает `ratings-<имя>.csv` в столбцах шаблона.

## Экспертная верификация на одном примере (T-607)

Протокол — `evals/validity/expert-protocol.md` (записан до проверки). Случай — M2 · dev-01 · cooperative из общего dev-прогона 24.12. Модели не вызываются, нужна сеть только для схем Kroki (или `--offline` с кэшем).

```
uv run reqgraph-evals expert build <прогоны>/M2/dev-01-cooperative-r1   # evals/validity/expert/page.html (документы, бриф и интервью, форма из 4 пунктов), README.txt, package.zip с DOCX
uv run reqgraph-evals expert summary expert-<псевдоним>.csv              # сводка формы: оценки по пунктам, замечания по важности, итог
```

`page.html` открывается двойным щелчком без сети или как страница в Claude по публичной ссылке. Ответы хранятся в браузере специалиста; кнопка «Скачать файл» (или «Копировать», если скачивание закрыто) отдаёт `expert-<псевдоним>.csv`, его присылают автору. Аккаунт Claude не нужен.

## Пилот «человек вместо симулятора» (T-306)

Человек отвечает интервьюеру по карточке dev-сценария, вместо симулятора. Интервью идёт по одному ходу за вызов, между вызовами ждёт в чекпоинте (пауза и продолжение, как у `reqgraph interview`):

```bash
uv run reqgraph-evals human card dev-01                       # карточка: персона, бриф, правила, скрытые требования
uv run reqgraph-evals human start dev-01 --max-turns 30       # новая сессия, первый вопрос (JSON)
uv run reqgraph-evals human answer <сессия> --text-file a.txt --told H-013,H-014   # ответ, следующий вопрос
uv run reqgraph-evals human finish <сессия>                   # закончить: агенты, проверки, CSV и диалог
uv run reqgraph-evals human page <сессия> --out <папка> [--turn-file <ход.json>]   # мост к странице пилота
uv run reqgraph-evals metrics reports/interview-<дата>-human-dev-01-r1.csv --runs runs/human   # recall, как у симулятора
```

Сессии — в `evals/runs/human/<сценарий>-cooperative-r<n>/`, итог — `reports/interview-<дата>-human-<сценарий>-r<n>.csv` (метод `M2-human`) и диалог в `reports/dialogs/`. Правила ответа — `reqgraph_evals/prompts/human/rules.md`: те же, по которым отвечает симулятор с характером «сотрудничающий». Отметки рассказанных требований необязательны; неизвестный номер отклоняется до отправки ответа.

**Страница** `evals/human/page.html` публикуется как артефакт claude.ai (данные `db`, отправка в сессию через комментарии). Ключи моделей есть только в облачной сессии Claude, поэтому интервью идёт там: страница сохраняет ответ в данных артефакта и будит сессию, сессия применяет ход командой `human page --turn-file` и кладёт следующий вопрос обратно. Тексты передаются файлами, без пересказа. Если страница не может разбудить сессию, она просит написать в чат «ответил».

**Похож ли симулятор на человека (T-609; отменена 27.12 решением автора, инструмент остаётся).** Протокол — `validity/simulator-protocol.md`, инструкция участнику — `validity/simulator/participant.md`, журнал сессий — `validity/simulator/sessions.csv` (шаблон рядом; пути — от папки журнала).

```bash
uv run reqgraph-evals interview --scenarios dev-02 --max-turns <N> --repeat-from <K> --tag t609-S01   # симулятор всеми характерами на ту же длину
uv run reqgraph-evals simvalid report                      # recall и признаки ответов, самый близкий характер, итог правила
uv run reqgraph-evals simvalid replay <human.jsonl> --scenario dev-02 --out <папка>   # те же вопросы симулятору (нужна сеть)
uv run reqgraph-evals simvalid sheet                       # слепой лист «факт не из карточки» для ручной разметки
uv run reqgraph-evals simvalid extra validity/simulator/extra-sheet.csv   # доля лишних фактов по ручным отметкам
```

## Интервью с симулятором заказчика (T-302)

```bash
uv run reqgraph-evals interview --scenarios dev-01 --max-turns 20                 # 3 характера
uv run reqgraph-evals interview --characters vague --interviewer free --tag m1    # без трекера покрытия (M1)
```

Интервьюер задаёт вопросы, симулятор отвечает по скрытым требованиям сценария, Analyst пишет требования после каждого ответа, затем весь конвейер. Отчёт `reports/interview-YYYY-MM-DD-<профиль>-<интервьюер>[-tag].csv|md` — строка на сценарий, характер и повтор: модели всех ролей, температуры агентов и симулятора, seed, хэши промптов, версия пакета, вопросов, чем кончилось интервью, сколько скрытых требований (вне брифа) рассказано полностью, только упомянуто, сколько неверных чисел не поправлено, сколько рассказанного не в области вопроса, покрытие, требований в графе, ошибок проверок, вызовы, токены, $ и время. В отчёте интервью — рассказано типовых и уникальных (T-308). Диалоги для ручной проверки — `reports/dialogs/<имя отчёта>/`: каждый ответ с тем, что и как он рассказал; проекты прогонов — `runs/<дата>/interview/` (не в git), из них считает метрики T-304. Test-сценарии этой командой не запускаются.

## Шаг выбора симулятора (T-309)

```bash
uv run python -m reqgraph_evals.simprobe --out reports/simprobe-<дата>.json                       # Qwen 3.8 27B, 2 повтора
uv run python -m reqgraph_evals.simprobe --models openrouter/qwen/qwen3.8-27b,groq/qwen/qwen3.8-27b --repeat 3 --out …
```

Повторяет шаг выбора симулятора на 10 вопросах из диалогов T-305 v3 (`reports/dialogs/interview-2026-10-29-free-coverage-t305-12-v3*`) с тем же промптом и тем же правилом кода, что `Stakeholder.answer`. Для каждого вопроса заданы требования, которые хороший выбор называет; в отчёте на вызов — выбранные id, сколько из ожидаемых названо, сколько лишних нерассказанных (подсказка без вопроса), сколько повторов, токены и $. Нужна сеть.

## Режим рассуждений симулятора и судьи (T-310)

```bash
uv run python -m reqgraph_evals.simprobe --reasoning off --out reports/simprobe-<дата>-off.json   # on | low | off
uv run python -m reqgraph_evals.judgeprobe --reasoning off --out reports/judgeprobe-<дата>-off.json
```

`--reasoning` подставляет параметр OpenRouter `reasoning` для измеряемой модели только на время прогона (`on` — без параметра, как у провайдера по умолчанию; `low` — короткие рассуждения; `off` — без рассуждений); постоянная настройка — `model_settings` в `roles.yaml`. `judgeprobe` заново решает эталоны, размеченные автором (`labels/*check-dev03*`, `labels/*v8-levels*`), с теми же кандидатами и промптом судьи и считает каппу с человеком, токены и $. Нужна сеть.

## Проверка судьи двумя людьми (T-608)

Протокол, правила разметки и правило решения — `validity/judge-protocol.md`. Без сети и без LLM: вердикты судьи берутся из сохранённых пар.

```bash
uv run reqgraph-evals judge-check build                     # 200 эталонов dev-матрицы 05.11, по 40 на метод, страты «характер × вердикт»; ключ — validity/judge/.key.csv (не открывать)
uv run reqgraph-evals judge-check label --rater <имя>       # разметка в терминале: f / p / n и комментарий, q — пауза; файл validity/judge/labels-<имя>.csv
uv run reqgraph-evals judge-check agree validity/judge/labels-a.csv validity/judge/labels-b.csv                                   # люди между собой и consensus.csv для обсуждения
uv run reqgraph-evals judge-check agree validity/judge/labels-a.csv validity/judge/labels-b.csv --consensus validity/judge/consensus.csv [--full-labels validity/judge-full/consensus.csv]   # судья против людей, по методам, правило; reports/judge-validity-<дата>.md
uv run reqgraph-evals judge-check full-build --pairs <pairs.csv> --runs <проекты>   # 40 эталонов со всеми требованиями графа; нужны сохранённые проекты прогонов
```

## Метрики и results.csv (T-304)

```bash
uv run reqgraph-evals metrics reports/interview-<…>.csv --runs runs/<дата>/interview   # по сохранённым прогонам
uv run reqgraph-evals matrix --scenarios dev-01 --methods M2,M1 --repeat 1 --max-usd 1   # прогнать и посчитать
uv run reqgraph-evals label reports/labels/pairs-results-<…>.csv                          # ручная разметка 20% пар
uv run reqgraph-evals agreement reports/labels/pairs-results-<…>.csv                      # каппа Коэна судьи и человека
```

`results-YYYY-MM-DD-<профиль>[-tag].csv` — строка на прогон: модели всех ролей, температуры, seed, хэши промптов, версия пакета, модель судьи и эмбеддингов, апстримы за Polza.ai или OpenRouter (`upstreams`: роль=апстрим×вызовов, судья тоже), вопросов, recall и recall_all, найдено из скрытых, recall на 10 вопросов, recall по группам — типовые и уникальные (T-308: скрытых, найдено и доля в каждой группе; пусто, если эталон не размечен), требований, ambiguity, validity, soundness, trace coverage, orphan rate, ошибок, вызовы LLM (с судьёй), токены, $ и минуты работы моделей. `labels/pairs-*.csv` — каждая пара «эталон — кандидат» с близостью и решением судьи; `labels/pairs-*.human.csv` — ручная разметка (ответы сохраняются сразу, разметку можно прервать и продолжить); `labels/agreement-*.md` — каппа и доля совпадений. Как считаются метрики — 09_eval.

`matrix` (T-405, T-406): методы — `--methods M2,M1,B1,B2,B3` (и абляции A1–A3). `--max-usd` — лимит $ на весь запуск (прогоны, симулятор, судья; по умолчанию $1, больше $5 — только с `--allow-over-5`): когда он потрачен, новые прогоны не начинаются, каждый пропущенный — строка «лимит $ запуска исчерпан»; прогон, который уже идёт, доигрывается. Test-сценарии команда запускает только с `--final` (финальная матрица S6, T-602): сценарии перечислены явно, печать цела, план анализа утверждён автором (строка «> **Утверждён автором ДД.ММ.ГГГГ**») и закоммичен; отчёты — `reports/final/`, проекты — `runs/final/`, sha256 печати и плана — в `.md`. В конце `results-*.md` — сводка по методам: средние по прогонам без ошибки, $ и минуты по всем, графики Mermaid (GitHub рисует их сам). Гоняется в облачной сессии Claude: ключи моделей — в настройках её среды.

Курс рубля для счёта Polza.ai (по нему рублёвый счёт переводится в доллары: `--max-usd`, `cost_usd`) `matrix` берёт сам в начале запуска: с `--final` — курс ЦБ на сегодня с www.cbr.ru, без него — `rub_per_usd` из roles.yaml (`--rub-per-usd cbr|roles|<курс>`, для курса вручную — `--rate-date <ГГГГ-ММ-ДД>`). roles.yaml при этом не меняется (заморожен до конца S6, T-601): курс живёт только в этом запуске и записывается в `results-*.csv` (колонки `rub_per_usd` и `rate_source`, например `ЦБ 2027-01-24`) и в конец `.md` вместе с лимитом в рублях. Курс хранится рядом с файлом хода (`results-….rate.json`), поэтому продолжение через `--resume` считает по тому же курсу. Если сайт ЦБ закрыт в среде, финальная матрица не начинается и подсказывает ручной режим. `reqgraph-evals rate` по-прежнему показывает курс (и `--write` ставит его в roles.yaml — для запусков вне S6).

## Analyst на dev-брифах (T-202)

Три черновика dev-брифов — `scenarios/dev-01…03/brief.md` (стоматология, пекарня с доставкой, библиотека вуза; малый, средний и крупный): на них настраиваются промпты агентов. Скрытые требования и персоны к ним — в тех же папках (T-303); 12 test-сценариев не открываются до S6.

```bash
uv run reqgraph-evals analyst --repeat 3                 # free-профиль, все dev-брифы
uv run reqgraph-evals analyst --scenarios dev-02 --tag try
```

Прогоняет только intake → Analyst и затем те же проверки, что `reqgraph check`. Отчёт `reports/analyst-YYYY-MM-DD-<профиль>[-tag].csv` — строка на сценарий и повтор (модель, провайдер, температура, seed, хэш промпта, версия пакета, вызовы, токены, $, время, применён ли патч, был ли повтор, сколько отброшено, число требований и ролей, требования с нарушениями ISO-001/003 и их доля, счётчики ISO-001…005, TRC-001, TRC-006, ошибка прогона) и `.md` со сводкой. Порог T-202 — не больше 15% требований с нарушениями ISO-001/003.

## Modeler на dev-брифах (T-203)

```bash
uv run reqgraph-evals modeler --repeat 3
```

Прогоняет intake → Analyst → Modeler и затем все проверки. Отчёт `reports/modeler-YYYY-MM-DD-<профиль>[-tag].csv|md`: модель и провайдер Modeler, хэш его промпта, сколько ответов понадобилось (≤ 3), число ФТ, процессов, задач и сущностей, SCH-001…003, процессы с SND-001 и доля процессов без них, SND-002…004, TRC-002…004, токены, $ и время всех вызовов. Порог T-203 — SCH-002 чист во всех прогонах, без SND-001 — не меньше 80% процессов.

## Standards на dev-брифах (T-204)

```bash
uv run reqgraph-evals standards --repeat 3
```

intake → Analyst → Modeler → Standards и все проверки. Отчёт `reports/standards-YYYY-MM-DD-<профиль>[-tag].csv|md`: модель Standards, хэш промпта, был ли повтор, число разделов, пустых обязательных (TPL-001) и доля заполненных, терминов в глоссарии, длина назначения и области, токены, $ и время всех вызовов. Порог T-204 — не меньше 80% обязательных разделов.

## Цикл ремонта на dev-брифах (T-205)

```bash
uv run reqgraph-evals repair --repeat 3                     # Reviewer на LLM
uv run reqgraph-evals repair --repeat 3 --reviewer template # абляция «без Reviewer»
```

Весь граф прогона в режиме brief: агенты, проверки, Reviewer и ремонт до сходимости, `needs_human` или лимита кругов. Отчёт `reports/repair-YYYY-MM-DD-<профиль>-<reviewer>[-tag].csv|md`: модели всех ролей, кругов ремонта, причина остановки, ошибок в первом и последнем отчёте, какие проверки остались с ошибками, ошибки SCH-* и процессы без ошибок SND-* (DoD S2), предупреждений, вызовов LLM, токены, $ и время. Критерий T-205 — каждый прогон сходится или останавливается с needs_human.
