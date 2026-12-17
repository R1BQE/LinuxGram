# Карта модулей исходного кода

Документ показывает, где искать реализацию. Список сверяется с текущей структурой репозитория; детали поведения следует подтверждать по исходникам.

## Корень пакета

| Путь | Назначение |
|---|---|
| `linuxgram/__main__.py` | Точка входа, инициализация GTK/GStreamer и GLib asyncio loop |
| `linuxgram/app.py` | Gtk.Application, запуск авторизации, создание окон, Preferences |
| `linuxgram/__init__.py` | Инициализация Python-пакета |

## core/

| Путь | Назначение |
|---|---|
| `core/auth.py` | Авторизация Telegram, phone/code/2FA, AuthState |
| `core/client.py` | Фасад Telethon: диалоги, папки, сообщения, темы, профили, операции и события |
| `core/media.py` | Отправка и скачивание медиа, голосовые файлы, прогресс операций |

## ui/

| Путь | Назначение |
|---|---|
| `ui/login.py` | Интерфейс входа |
| `ui/window.py` | MainWindow, ChatRow, MessageRow, списки, горячие клавиши, история, composer, события и навигация |
| `ui/forward_dialog.py` | Выбор папки, чата и форумной темы для пересылки |
| `ui/search_dialog.py` | Поиск пользователей, групп и каналов и действия с результатами |
| `ui/profile_dialog.py` | Диалог профиля |
| `ui/widgets/inline_buttons.py` | Inline-клавиатуры и действия Telegram |
| `ui/widgets/media_download.py` | Управление загрузкой медиа |
| `ui/widgets/voice_player.py` | Виджет воспроизведения голосовых/аудиосообщений |
| `ui/widgets/voice_recorder.py` | Виджет записи голосовых сообщений |

## accessibility/

| Путь | Назначение |
|---|---|
| `accessibility/announcer.py` | ScreenReaderAnnouncer, GTK announcements и сообщения о событиях |
| `accessibility/focus.py` | FocusManager, стек фокуса, фокусировка и вспомогательная навигация |

## audio/

| Путь | Назначение |
|---|---|
| `audio/player.py` | GStreamer AudioPlayer |
| `audio/recorder.py` | GStreamer AudioRecorder |
| `audio/sound_effects.py` | Звуковые эффекты и пользовательские файлы звуков |
| `audio/sounds/` | Встроенные звуковые файлы |

## utils/

| Путь | Назначение |
|---|---|
| `utils/async_bridge.py` | GLib/asyncio integration, run_async, create_task_with_callback |
| `utils/config.py` | Config, горячие клавиши по умолчанию, XDG paths, credentials |
| `utils/formatting.py` | Форматирование текста, дат, медиа и превью |
| `utils/diagnostics.py` | Настройка приватного ротационного журнала и структурированные диагностические события |

## tests/

| Путь | Назначение |
|---|---|
| `tests/test_config_credentials.py` | Проверки загрузки Telegram API credentials из доступных источников |

На момент подготовки документации в репозитории есть один отдельный тестовый файл. Не следует утверждать, что проект уже покрыт полноценной автоматической регрессионной тестовой системой.

## Важные точки входа при работе над задачами

- Загрузка истории/переключение чатов: начните с `MainWindow._load_messages()`, затем изучите `LinuxGramClient.get_messages()`, пагинацию, обработчики событий и фокус.
- Горячие клавиши: изучите `Config.shortcut_bindings` и `DEFAULT_SHORTCUTS` в `utils/config.py`, а также установку/обработку контроллеров клавиатуры в `ui/window.py`.
- Preferences: `LinuxGramApplication._on_preferences()` в `app.py`.
- Авторизация: `app.py`, `core/auth.py`, `ui/login.py`.
- Пересылка: `ui/forward_dialog.py`, вызовы из `ui/window.py`, `LinuxGramClient.forward_messages()`.
- Поиск: `ui/search_dialog.py` и вызовы из `ui/window.py`; текущий поиск предназначен для пользователей, групп и каналов.
- AT-SPI и объявления: сначала `accessibility/`, затем конкретный виджет и место его создания.
- Голосовые сообщения: `audio/recorder.py`, `audio/player.py`, `core/media.py`, виджеты `ui/widgets/`.
