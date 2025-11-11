
# Pendle Pool Notifier (Telegram)

Бот присылает в Telegram уведомление, когда появляется новый пул проекта **Pendle**.
По умолчанию источник — публичный API DefiLlama (`/pools`), откуда фильтруются пулы проекта Pendle.
Можно подключить дополнительные источники (GraphQL subgraph) через `config.yaml`.

## Быстрый старт (Windows / macOS / Linux)

1) Создайте бота и получите токен у @BotFather (если уже есть — пропустите).
2) Узнайте свой `chat_id` (например, напишите боту @userinfobot или используйте любой способ получить свой Telegram ID).
3) Скачайте/распакуйте проект и перейдите в папку:
   ```
   cd pendle_pool_notifier
   ```
4) Создайте файл `.env` (скопируйте из `.env.template`) и впишите:
   ```
   TELEGRAM_BOT_TOKEN=ваш_токен
   TELEGRAM_CHAT_ID=ваш_chat_id
   ```
5) Установите зависимости (желательно в virtualenv):
   ```
   python -m venv .venv
   .venv\Scripts\activate   # Windows
   # source .venv/bin/activate  # macOS/Linux

   pip install -r requirements.txt
   ```
6) Запуск:
   ```
   python main.py
   ```
   На первом запуске бот «зафиксирует» все найденные текущие пулы (без уведомлений),
   затем каждые `poll_interval_sec` секунд будет проверять обновления.
   Если хотите получить уведомления вообще обо всех найденных пулах на первом прогоне — в `config.yaml` поставьте:
   ```
   suppress_initial_blast: false
   ```

## Как работает обнаружение
- Провайдер `defillama` запрашивает `https://yields.llama.fi/pools` и фильтрует записи с `project == "Pendle"`.
- Уникальность пула определяется полем `pool` (у DefiLlama), мы сохраняем его в локальную SQLite-базу `state.sqlite3`.
- Если появляется пул, которого раньше не было, бот отправляет уведомление в Telegram с названием, сетью, адресом (если есть), APY/TVL (если есть) и ссылкой.

## Подключение официальных сабграфов
В `config.yaml` есть шаблон секции `graphql`. Если у вас есть актуальные эндпоинты сабграфов Pendle, включите:
```yaml
providers:
  graphql:
    enabled: true
    headers:
      Content-Type: application/json
    endpoints:
      - endpoint: "https://api.thegraph.com/subgraphs/name/pendle-finance/pendle-v2-arbitrum"
        id_field: "id"
        query: |
          query {
            markets(first: 1000, orderBy: createdAt, orderDirection: desc) {
              id
              name
              address
            }
          }
```
При этом новые объекты из этого источника также будут учитываться. Уникальность формируется как `graphql:<id_field>`.

## Частые вопросы
- **Можно ли отслеживать только конкретную сеть/тип пула?**  
  Да, проще всего отфильтровать по `chain` или `symbol` перед отправкой (см. функцию `format_pool_msg`).
- **Как сделать, чтобы бот писал в группу/канал?**  
  В `TELEGRAM_CHAT_ID` укажите ID вашей группы/канала и добавьте туда бота как администратора (для каналов нужен `@username` и привязка).
- **Как запускать как сервис? (Windows)**  
  Самый простой способ — создать `.bat` c содержимым:
  ```
  @echo off
  call .venv\Scripts\activate
  python main.py
  ```
  И повесить на автозапуск, либо использовать NSSM/Task Scheduler.
- **Как часто проверяет?**  
  Настраивается в `config.yaml` параметром `poll_interval_sec` (по умолчанию 300 секунд).

## Отказ от ответственности
Источник DefiLlama может добавлять пулы с задержкой относительно появления на самом Pendle.
Для максимально оперативных уведомлений подключайте официальные сабграфы Pendle в секцию `graphql`.
