# Разработка и запуск LinuxGram

## Технологии

- Python (в `pyproject.toml` заявлена поддержка Python >= 3.10).
- GTK 4 и PyGObject.
- Telethon для Telegram API.
- asyncio с GLib event loop integration.
- GStreamer 1.0 для аудио.
- pytest / pytest-asyncio и инструменты качества кода перечислены в dev extras.

Фактические системные версии и зависимости зависят от дистрибутива. Для Debian/Ubuntu перечень системных пакетов находится в `packaging/debian/system-dependencies.txt`.

## Получение исходников

```bash
clear
git clone https://github.com/R1BQE/LinuxGram.git
cd LinuxGram
```

Основная ветка проекта — `main`.

## Установка системных зависимостей (Debian/Ubuntu)

```bash
clear
sudo apt update
xargs -r sudo apt install -y < packaging/debian/system-dependencies.txt
```

Команда устанавливает пакеты из списка проекта: среди прочего Python/venv, GTK 4, GStreamer и GeoClue. Сначала просмотрите список, если не хотите устанавливать всё автоматически.

## Сборка

```bash
clear
./build.sh
```

Скрипт сборки создаёт/использует локальное виртуальное окружение `.venv`, устанавливает Python-зависимости и сам пакет, выполняет проверки импортов. Текущий README указывает, что скрипт также получает последние изменения из `origin/main`. Перед запуском учитывайте, что локальные незакоммиченные изменения могут быть затронуты обычным `git pull`; проверяйте `git status` заранее.

## Запуск

```bash
clear
./run.sh
```

Также можно запустить модуль из активированного окружения:

```bash
clear
source .venv/bin/activate
python -m linuxgram
```

## Telegram API credentials

Для исходников необходимы собственные Telegram API credentials. Получить их можно на https://my.telegram.org.

Поддерживаемые источники в текущем коде:
1. Переменные окружения `TELEGRAM_API_ID` и `TELEGRAM_API_HASH`, если заданы обе.
2. Сгенерированный при сборке модуль `linuxgram._build_config`, если он присутствует.
3. Приватный файл `~/.config/linuxgram/credentials.json`.

Пример создания приватного файла:

```bash
clear
install -d -m 700 "$HOME/.config/linuxgram"
cat > "$HOME/.config/linuxgram/credentials.json" <<'EOF'
{
  "api_id": 123456,
  "api_hash": "PUT_YOUR_API_HASH_HERE"
}
EOF
chmod 600 "$HOME/.config/linuxgram/credentials.json"
```

Замените значения на собственные. Не добавляйте этот файл в Git, не публикуйте API hash и не прикладывайте credentials к логам или issue.

## Каталоги пользователя

По умолчанию (если не переопределены XDG-переменные):

| Назначение | Путь |
|---|---|
| Настройки | `~/.config/linuxgram/config.json` |
| API credentials | `~/.config/linuxgram/credentials.json` |
| Telethon session | `~/.local/share/linuxgram/session.session` |
| Загруженные файлы | `~/.local/share/linuxgram/downloads/` |
| Кэш приложения | `~/.cache/linuxgram/` |
| Голосовые файлы в кэше | `~/.cache/linuxgram/voice/` |

Не удаляйте каталог данных при очистке кэша: там хранится Telegram session. В проекте есть миграция каталогов прежнего имени AccessGram.

## Конфигурация

Класс `Config` и XDG-пути находятся в `linuxgram/utils/config.py`. Настройки сохраняются в JSON атомарной записью через временный файл и rename. API credentials не являются обычными настройками Preferences.

В конфигурации есть параметры загрузки истории, объявления, таймаут активности, назначения горячих клавиш, громкости, записи голоса и звуковых эффектов.

## Логи и диагностика

Приложение настраивает Python logging в `linuxgram/app.py` на уровне INFO с timestamp, именем logger и уровнем. Для расследования ошибки фиксируйте:
- точный сценарий воспроизведения;
- версию LinuxGram и commit SHA;
- дистрибутив и версии GTK/PyGObject/GStreamer;
- скринридер и его версию;
- релевантный traceback и сообщения logger.

Перед публикацией логов удаляйте телефоны, имена, usernames, текст переписки, пути с личными данными, API credentials и иные секреты.

## Обязательное сопровождение изменений документацией

Обновление документации входит в Definition of Done для каждой задачи. При изменении кода или поведения сначала изучите связанные документы, а затем внесите необходимые изменения в документацию одновременно с реализацией.

Выбирайте документы по характеру изменения: `FEATURES.md` и `ROADMAP.md` для состояния функций и плана; `ARCHITECTURE.md` и `MODULES.md` для структуры и потоков данных; `ACCESSIBILITY.md` для клавиатуры, фокуса и AT-SPI; этот файл для зависимостей, установки и конфигурации; `TESTING.md` для проверок; `DECISIONS.md` для существенных решений; `README.md` для пользовательских инструкций и горячих клавиш.

Документируйте фактическое состояние: отделяйте реализованное от запланированного и проверенное от непроверенного. Не откладывайте обновление на следующую задачу. В отчёте указывайте изменённые документы; если обновление не требуется, кратко обоснуйте это.

## Правила безопасной разработки

- Не изменяйте session и credentials при тестировании.
- Не используйте реальную личную переписку в автоматических тестах.
- Не удаляйте файлы из `~/.local/share/linuxgram/` при очистке кэша.
- GTK widgets изменяйте в главном потоке.
- Используйте существующий GLib/asyncio bridge.
- Проверяйте все callsites изменяемых методов.
- При изменении UI проверяйте AT-SPI и клавиатурный сценарий.
