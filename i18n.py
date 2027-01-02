"""Localized UI for Telegram and the mini-app (Russian, English, Chinese).

The active language is stored per Telegram user in db.users.language.  A
ContextVar lets existing handlers use i18n.t() without changing every function
signature; it is set by the update middleware and by aiohttp requests.
"""

from contextlib import contextmanager
from contextvars import ContextVar


LANGUAGES = {
    "ru": {"name": "Русский", "emoji": "🇷🇺", "system": "русском"},
    "en": {"name": "English", "emoji": "🇬🇧", "system": "English"},
    "zh": {"name": "中文", "emoji": "🇨🇳", "system": "китайском (упрощённый)"},
}
SUPPORTED = tuple(LANGUAGES)
FIRST_LANGUAGE_TEXT = (
    "🌐 Выберите язык / Choose your language / 请选择语言\n\n"
    "Это первый шаг — выбор сохранится. / This is the first step — your choice will be saved. / "
    "这是第一步，选择会被保存。"
)
PRIVATE_NOTICE = (
    "🔒 <b>Приватный бот</b> / <b>Private bot</b> / <b>私有机器人</b>\n\n"
    "Доступ — по личному приглашению владельца. / Access is by personal invitation from the owner. / "
    "请通过所有者的个人邀请获得访问权限。"
)
_current_language: ContextVar[str] = ContextVar("armani_ui_language", default="ru")


def normalize(language: str | None) -> str:
    value = str(language or "ru").strip().lower()
    return value if value in LANGUAGES else "ru"


def is_supported(language: str | None) -> bool:
    return str(language or "").strip().lower() in LANGUAGES


def current_language() -> str:
    return _current_language.get()


@contextmanager
def use_language(language: str | None):
    token = _current_language.set(normalize(language))
    try:
        yield
    finally:
        _current_language.reset(token)


# key: (Russian, English, Simplified Chinese)
_TRANSLATIONS: dict[str, tuple[str, str, str]] = {
    "common.back": ("↩️ В меню", "↩️ Back to menu", "↩️ 返回主菜单"),
    "common.cancel": ("Отмена", "Cancel", "取消"),
    "common.save": ("Сохранить", "Save", "保存"),
    "common.clear": ("Очистить", "Clear", "清空"),
    "common.close": ("Закрыть", "Close", "关闭"),
    "common.loading": ("Загрузка…", "Loading…", "加载中…"),
    "common.error": ("Ошибка", "Error", "错误"),
    "menu.chat": ("💬 Чат", "💬 Chat", "💬 聊天"),
    "menu.text": ("💬 Текст", "💬 Text", "💬 文本"),
    "menu.code": ("💻 Код", "💻 Code", "💻 代码"),
    "menu.image": ("🎨 Картинка", "🎨 Image", "🎨 图像"),
    "menu.agent": ("🤖 Агент", "🤖 Agent", "🤖 智能体"),
    "menu.model": ("⚙️ Модель", "⚙️ Model", "⚙️ 模型"),
    "menu.history": ("🗂 История", "🗂 History", "🗂 历史记录"),
    "menu.files": ("📁 Файлы", "📁 Files", "📁 文件"),
    "menu.services": ("🔗 Сервисы", "🔗 Services", "🔗 服务"),
    "menu.history_chats": ("🗂 История чатов", "🗂 Chat history", "🗂 聊天记录"),
    "menu.unavailable": ("🗂 Чаты недоступны (нет мини-апа)", "🗂 Chats unavailable (no mini-app)", "🗂 聊天不可用（没有小程序）"),
    "menu.choose": ("Напиши запрос — бот сам выберет формат:", "Write a request — the bot will choose the format:", "发送请求，机器人会自动选择格式："),
    "menu.main": ("Главное меню:", "Main menu:", "主菜单："),
    "menu.continue": ("💬 Продолжить", "💬 Continue", "💬 继续"),
    "menu.new_chat": ("➕ Новый чат", "➕ New chat", "➕ 新聊天"),
    "menu.cancel_request": ("Отменить запрос", "Cancel request", "取消请求"),
    "menu.menu": ("☰ Меню", "☰ Menu", "☰ 菜单"),
    "follow.question": ("Что дальше?", "What next?", "接下来做什么？"),
    "mode.auto": (
        "💬 Чат\n\nНапиши запрос: текст, код или картинку — я сам выберу формат.",
        "💬 Chat\n\nWrite a request: text, code or an image — I’ll choose the format myself.",
        "💬 聊天\n\n发送请求：文本、代码或图片——我会自动选择格式。",
    ),
    "mode.text": (
        "💬 Текст\n\nПришли вопрос — отвечу с учётом памяти и контекста чата.",
        "💬 Text\n\nAsk a question — I’ll answer using memory and chat context.",
        "💬 文本\n\n发送问题，我会结合记忆和聊天上下文回答。",
    ),
    "mode.code": (
        "💻 Код\n\nПришли задачу — напишу код.",
        "💻 Code\n\nSend a task — I’ll write the code.",
        "💻 代码\n\n发送任务，我会编写代码。",
    ),
    "mode.image": (
        "🎨 Картинка\n\nОпиши, что нарисовать.\nИли пришли фото с подписью, что сделать — перерисую.",
        "🎨 Image\n\nDescribe what to draw.\nOr send a photo with an instruction and I’ll edit it.",
        "🎨 图像\n\n描述要绘制的内容。\n或发送带说明的照片，我会进行编辑。",
    ),
    "mode.agent": (
        "🤖 Агент\n\nАвтономный исполнитель: сам планирует шаги, пишет и проверяет код, "
        "ищет в интернете, ведёт заметки, работает с GitHub (после привязки).\n\n"
        "Примеры: «сделай сайт-визитку кофейни», «найди цены на турки и сравни», "
        "«напиши и протестируй функцию…»",
        "🤖 Agent\n\nAutonomous executor: plans steps, writes and tests code, "
        "searches the web, keeps notes and works with GitHub after linking it.\n\n"
        "Examples: “make a café landing page”, “find and compare tea prices”, “write and test a function…”",
        "🤖 智能体\n\n自主执行器：规划步骤、编写和测试代码、搜索网络、记录笔记，\n链接 GitHub 后可使用 GitHub。\n\n"
        "例如：“制作咖啡馆网站”“查找并比较茶叶价格”“编写并测试函数”…",
    ),
    "status.auto": ("Чат", "Chat", "聊天"),
    "status.text": ("Текст", "Text", "文本"),
    "status.code": ("Код", "Code", "代码"),
    "status.image": ("Генерация", "Image", "图像"),
    "status.agent": ("Агент", "Agent", "智能体"),
    "status.thinking": ("⏳ Думаю", "⏳ Thinking", "⏳ 正在思考"),
    "status.code_writing": ("⏳ Пишу код", "⏳ Writing code", "⏳ 正在编写代码"),
    "status.eta": ("{label}… ~{seconds} с", "{label}… ~{seconds}s", "{label}… 约 {seconds} 秒"),
    "status.eta_remaining": ("{label}… осталось ~{seconds} с", "{label}… about {seconds}s left", "{label}… 还剩约 {seconds} 秒"),
    "status.finalizing": ("{label}… финализирую", "{label}… finalizing", "{label}… 正在生成"),
    "agent.working_label": ("🤖 Агент работает", "🤖 Agent is working", "🤖 智能体工作中"),
    "start.greeting": ("ARMANI AI · привет, {name}", "ARMANI AI · Hello, {name}", "ARMANI AI · 你好，{name}"),
    "start.invite": ("🔑 Приглашение принято — доступ открыт. Добро пожаловать!", "🔑 Invite accepted — access granted. Welcome!", "🔑 邀请已接受 — 已获得访问权限。欢迎！"),
    "start.code": ("🔑 Код принят — доступ открыт.", "🔑 Code accepted — access granted.", "🔑 代码已接受 — 已获得访问权限。"),
    "start.private": ("🔒 <b>Приватный бот</b>\n\nДоступ — по личному приглашению владельца.", "🔒 <b>Private bot</b>\n\nAccess is by personal invitation from the owner.", "🔒 <b>私有机器人</b>\n\n请通过所有者的个人邀请获得访问权限。"),
    "language.title": ("🌐 Выберите язык", "🌐 Choose your language", "🌐 请选择语言"),
    "language.subtitle": ("Выберите язык интерфейса и ответов бота", "Choose the interface and bot response language", "选择界面和机器人回复的语言"),
    "language.changed": ("✅ Язык изменён: {language}", "✅ Language changed: {language}", "✅ 已切换语言：{language}"),
    "language.current": ("Текущий язык: {language}", "Current language: {language}", "当前语言：{language}"),
    "nav.chats": ("Чаты", "Chats", "聊天"),
    "nav.back": ("Назад", "Back", "返回"),
    "nav.back_chats": ("Назад к чатам", "Back to chats", "返回聊天"),
    "nav.memory": ("Память", "Memory", "记忆"),
    "nav.language": ("Язык", "Language", "语言"),
    "nav.services": ("Сервисы", "Services", "服务"),
    "nav.files": ("Файлы", "Files", "文件"),
    "chat.new": ("Новый", "New", "新建"),
    "chat.edit": ("Изменить", "Edit", "编辑"),
    "chat.delete": ("Удалить", "Delete", "删除"),
    "chat.share": ("Поделиться", "Share", "分享"),
    "chat.send": ("Отправить", "Send", "发送"),
    "chat.message": ("Сообщение…", "Message…", "消息…"),
    "chat.choose": ("Выберите чат или напишите сообщение", "Choose a chat or write a message", "选择聊天或发送消息"),
    "chat.user": ("Пользователь", "You", "用户"),
    "chat.bot": ("ARMANI AI", "ARMANI AI", "ARMANI AI"),
    "chat.empty": ("Чат пуст — напишите боту.", "Chat is empty — write to the bot.", "聊天为空 — 给机器人发消息。"),
    "chat.thinking": ("Думаю…", "Thinking…", "思考中…"),
    "chat.drawing": ("Рисую — до минуты…", "Drawing — up to a minute…", "正在绘制 — 最多一分钟…"),
    "chat.current": ("✓ Это текущий чат бота", "✓ This is the bot’s current chat", "✓ 这是机器人当前聊天"),
    "chat.make_current": ("Сделать текущим чатом", "Make current chat", "设为当前聊天"),
    "chat.created": ("Создан: {title}", "Created: {title}", "已创建：{title}"),
    "chat.renamed": ("Переименовано", "Renamed", "已重命名"),
    "chat.deleted": ("Чат удалён", "Chat deleted", "聊天已删除"),
    "chat.delete_confirm": ("Удалить чат со всей историей?", "Delete the chat and its entire history?", "删除聊天及全部历史记录？"),
    "chat.rename_title": ("Переименовать чат", "Rename chat", "重命名聊天"),
    "chat.copy": ("копировать", "copy", "复制"),
    "chat.copied": ("Скопировано", "Copied", "已复制"),
    "chat.load_error": ("Ошибка загрузки", "Loading error", "加载错误"),
    "chat.network_error": ("Сеть: попробуйте ещё раз", "Network: try again", "网络错误：请重试"),
    "chat.select_first": ("Сначала выберите чат", "Choose a chat first", "请先选择聊天"),
    "chat.share_copied": ("Ссылка скопирована", "Link copied", "链接已复制"),
    "chat.share_unavailable": ("Ссылка недоступна", "Link unavailable", "链接不可用"),
    "memory.title": ("Память", "Memory", "记忆"),
    "memory.description": (
        "Здесь вы сами редактируете сведения о себе. Автопамять пополняется только из ваших явных утверждений, а не из ответов бота.",
        "Edit information about yourself here. Auto memory is added only from your explicit statements, never from bot answers.",
        "在这里编辑关于你的信息。自动记忆仅来自你的明确陈述，不会来自机器人回复。",
    ),
    "memory.label": ("Сведения, которые учитываются в чатах", "Information used in chats", "用于聊天的信息"),
    "memory.placeholder": (
        "Например: я живу в Казани. Я учусь в университете. Я увлекаюсь фотографией.",
        "For example: I live in Kazan. I study at a university. I am into photography.",
        "例如：我住在喀山。我在大学学习。我喜欢摄影。",
    ),
    "memory.save": ("Сохранить", "Save", "保存"),
    "memory.clear": ("Очистить", "Clear", "清空"),
    "memory.loaded": ("Память используется во всех чатах.", "Memory is used in all chats.", "记忆将用于所有聊天。"),
    "memory.saving": ("Сохранение…", "Saving…", "保存中…"),
    "memory.saved": ("Память сохранена.", "Memory saved.", "记忆已保存。"),
    "memory.cleared": ("Память очищена.", "Memory cleared.", "记忆已清空。"),
    "memory.load_error": ("Не удалось загрузить память. Попробуйте ещё раз.", "Could not load memory. Try again.", "无法加载记忆。请重试。"),
    "memory.save_error": ("Не удалось сохранить память.", "Could not save memory.", "无法保存记忆。"),
    "memory.clear_confirm": ("Очистить всю долговременную память?", "Clear all long-term memory?", "清空全部长期记忆？"),
    "language.mini_title": ("Язык интерфейса", "Interface language", "界面语言"),
    "language.mini_first": (
        "Выберите язык интерфейса. Это первый шаг — выбор сохранится.",
        "Choose the interface language. This is the first step; your choice will be saved.",
        "选择界面语言。这是第一步，选择会被保存。",
    ),
    "language.mini_description": ("Выберите язык чатов и мини-приложения", "Choose the chat and mini-app language", "选择聊天和小程序语言"),
    "answer.request": ("Запрос", "Request", "请求"),
    "answer.answer": ("Ответ нейронки", "AI answer", "AI 回复"),
    "answer.copy_all": ("Скопировать всё", "Copy all", "复制全部"),
    "answer.copied": ("Скопировано", "Copied", "已复制"),
    "answer.copy": ("копировать", "copy", "复制"),
    "share.reading": ("Чат «{title}» · режим чтения", "Chat “{title}” · reading mode", "聊天“{title}” · 阅读模式"),
}

# Additional interface strings.  Keeping these in the same three-column catalog
# makes missing translations visible to validate_catalog() and the regressions.
_TRANSLATIONS.update({
    "start.hello": ("привет, {name}", "Hello, {name}", "你好，{name}"),
    "menu.language": ("🌐 Язык", "🌐 Language", "🌐 语言"),
    "language.first": (
        "🌐 Выберите язык\nЭто первый шаг — выбор сохранится.",
        "🌐 Choose your language\nThis is the first step — your choice will be saved.",
        "🌐 请选择语言\n这是第一步，选择会被保存。",
    ),
    "new.created": (
        "🆕 Новый чат создан: <b>{title}</b>\nКонтекст чистый — просто пиши, я в режиме текста.",
        "🆕 New chat created: <b>{title}</b>\nA clean context — just write, I’m in Text mode.",
        "🆕 已创建新聊天：<b>{title}</b>\n上下文已清空——直接输入，我现在是“文本”模式。",
    ),
    "cancel.done": ("Отменено.", "Cancelled.", "已取消。"),
    "follow.continue": ("Продолжаем здесь", "Continuing here", "继续在这里"),
    "follow.created": ("Новый чат создан", "New chat created", "已创建新聊天"),
    "follow.created_message": ("🆕 Новый чат создан — пиши вопрос.", "🆕 New chat created — send your question.", "🆕 已创建新聊天——请发送问题。"),
    "models.title": (
        "Модель: сейчас <b>{tier}</b>\n{description}\n\nВыбери уровень:",
        "Model: current <b>{tier}</b>\n{description}\n\nChoose a level:",
        "模型：当前为 <b>{tier}</b>\n{description}\n\n请选择级别：",
    ),
    "models.choose": ("Выбери уровень:", "Choose a level:", "请选择级别："),
    "models.unknown": ("Неизвестная модель", "Unknown model", "未知模型"),
    "models.carbon_unavailable": ("Доступ к Carbon не настроен", "Carbon access is not configured", "尚未配置 Carbon 访问"),
    "models.carbon_prompt": (
        "🔒 <b>Carbon</b>\n\nВведи пароль для доступа к модели. Отмена — /cancel",
        "🔒 <b>Carbon</b>\n\nEnter the password to access this model. Cancel with /cancel",
        "🔒 <b>Carbon</b>\n\n输入密码以访问此模型。取消请使用 /cancel",
    ),
    "models.password_empty": ("Введи пароль цифрами или /cancel", "Enter the password or /cancel", "请输入密码或使用 /cancel"),
    "models.password_invalid": ("🔒 Неверный пароль. Попробуй ещё раз или /cancel", "🔒 Incorrect password. Try again or use /cancel", "🔒 密码错误。请重试或使用 /cancel"),
    "models.unlocked": ("✓ Доступ к <b>{tier}</b> открыт.\n\n{description}", "✓ Access to <b>{tier}</b> granted.\n\n{description}", "✓ 已解锁 <b>{tier}</b>。\n\n{description}"),
    "models.changed": ("✓ Уровень: <b>{tier}</b>\n\n{description}", "✓ Level: <b>{tier}</b>\n\n{description}", "✓ 级别：<b>{tier}</b>\n\n{description}"),
    "models.selected": ("Модель: {tier} {emoji}", "Model: {tier} {emoji}", "模型：{tier} {emoji}"),
    "tier.flash.desc": ("быстрый — для повседневных вопросов", "fast — for everyday questions", "快速——适用于日常问题"),
    "tier.neon.desc": ("умнее и креативнее — для сложных задач", "smarter and more creative — for complex tasks", "更智能且更有创意——适用于复杂任务"),
    "tier.carbon.desc": (
        "универсальный супер-агент: текст, анализ, инструменты и код",
        "universal super-agent: text, analysis, tools and coding",
        "全能超级代理：文本、分析、工具与编程",
    ),
    "history.title": ("📜 Чаты · текущий: <b>{title}</b>\nТапни чат — продолжить. ✏️ переименовать · 🗑 удалить · 📤 файл/ссылка", "📜 Chats · current: <b>{title}</b>\nTap a chat to continue. ✏️ rename · 🗑 delete · 📤 file/link", "📜 聊天 · 当前：<b>{title}</b>\n点按聊天以继续。✏️ 重命名 · 🗑 删除 · 📤 文件/链接"),
    "history.fallback": ("📜 История чатов:", "📜 Chat history:", "📜 聊天记录："),
    "history.created": ("Новый чат создан", "New chat created", "已创建新聊天"),
    "history.created_message": ("🆕 Создан <b>{title}</b> — он теперь текущий.", "🆕 Created <b>{title}</b> — it is now current.", "🆕 已创建 <b>{title}</b>——它现在是当前聊天。"),
    "history.not_found": ("Чат не найден", "Chat not found", "未找到聊天"),
    "history.opened": ("Открыт: {title}", "Opened: {title}", "已打开：{title}"),
    "history.opened_message": ("✓ Ты в чате <b>{title}</b> — пишешь сюда.", "✓ You’re in <b>{title}</b> — write here.", "✓ 你已进入 <b>{title}</b>——在这里发消息。"),
    "history.rename_prompt": ("✏️ Напиши новое название чата одним сообщением.\n(/cancel — отмена)", "✏️ Send a new chat title in one message.\n(/cancel to cancel)", "✏️ 用一条消息发送新的聊天名称。\n（/cancel 取消）"),
    "history.rename_empty": ("Пришли название текстом или /cancel", "Send a title as text or use /cancel", "请发送文本标题或使用 /cancel"),
    "history.renamed": ("✓ Переименовано: <b>{title}</b>", "✓ Renamed: <b>{title}</b>", "✓ 已重命名：<b>{title}</b>"),
    "history.deleted": ("Чат удалён", "Chat deleted", "聊天已删除"),
    "history.deleted_message": ("🗑 Чат удалён.", "🗑 Chat deleted.", "🗑 聊天已删除。"),
    "history.share_prompt": ("Или поделись ссылкой — страница чата в мини-приложении:", "Or share a link — the chat page in the mini-app:", "或分享链接——在小程序中打开聊天页面："),
    "history.open_page": ("🔗 Открыть как страницу", "🔗 Open as page", "🔗 打开为页面"),
    "mode.unknown": ("Неизвестный режим", "Unknown mode", "未知模式"),
    "files.empty": ("📁 Папка агента пуста.\nКогда агент создаёт файлы (сайты, код, картинки) — они появляются здесь, и их можно забрать кнопками.", "📁 The agent folder is empty.\nWhen the agent creates files (sites, code, images), they appear here and can be downloaded.", "📁 智能体文件夹为空。\n智能体创建的文件（网站、代码、图像）会出现在这里，可以点击下载。"),
    "files.download_all": ("📦 Скачать всё (архив)", "📦 Download all (archive)", "📦 下载全部（压缩包）"),
    "files.open_site": ("🌐 Открыть сайт (превью)", "🌐 Open site (preview)", "🌐 打开网站（预览）"),
    "files.title": ("📁 <b>Файлы агента</b> ({count} шт., {size} КБ)\nНажми на файл — пришлю его сюда:", "📁 <b>Agent files</b> ({count} items, {size} KB)\nTap a file and I’ll send it here:", "📁 <b>智能体文件</b>（{count} 个，{size} KB）\n点按文件，我会发送到这里："),
    "files.not_found": ("Файл не найден", "File not found", "未找到文件"),
    "files.archive_empty": ("Папка пуста", "Folder is empty", "文件夹为空"),
    "files.archive_large": ("Слишком большой архив", "Archive is too large", "压缩包过大"),
    "files.archive_caption": ("📦 Все файлы проекта ({count} шт., {size} КБ)", "📦 All project files ({count} items, {size} KB)", "📦 全部项目文件（{count} 个，{size} KB）"),
    "agent.task_missing": ("Задача не найдена — напиши её заново", "Task not found — write it again", "未找到任务——请重新输入"),
    "agent.working": ("🤖 Агент работает… ~{seconds} с", "🤖 Agent is working… ~{seconds}s", "🤖 智能体工作中… 约 {seconds} 秒"),
    "agent.failed": ("⚠️ Агент упал с ошибкой ({error}). Попробуй ещё раз — задача не потеряна.", "⚠️ The agent stopped with an error ({error}). Try again — your task is not lost.", "⚠️ 智能体发生错误（{error}）。请重试——任务没有丢失。"),
    "agent.empty": ("⚠️ Агент вернул пустой ответ — попробуй переформулировать.", "⚠️ The agent returned an empty answer — try rephrasing.", "⚠️ 智能体返回了空回复——请重新描述。"),
    "agent.how": ("🤖 Как работал агент:\n", "🤖 How the agent worked:\n", "🤖 智能体的工作过程：\n"),
    "agent.partial": ("⚠️ {tools} — часть источников не ответила, но работа продолжена", "⚠️ {tools} — some sources did not respond, but work continued", "⚠️ {tools}——部分来源无响应，但工作继续。"),
    "agent.project_updated": ("📦 <b>Проект обновлён</b> — забирай как удобно:", "📦 <b>Project updated</b> — download it whenever you like:", "📦 <b>项目已更新</b>——随时下载："),
    "agent.open_site": ("🖥 Открыть сайт", "🖥 Open site", "🖥 打开网站"),
    "agent.download_archive": ("📦 Скачать архив", "📦 Download archive", "📦 下载压缩包"),
    "answer.long": ("▸ Ответ длинный — целиком в мини-приложении", "▸ The answer is long — read it in full in the mini-app", "▸ 回复较长——请在小程序中完整查看"),
    "answer.full": ("📄 Полный ответ", "📄 Full answer", "📄 完整回复"),
    "answer.empty": ("Пустой ответ", "Empty answer", "空回复"),
    "answer.truncated": ("… (ответ сокращён)", "… (answer shortened)", "……（回复已精简）"),
    "answer.empty_plain": ("(пустой ответ)", "(empty answer)", "（空回复）"),
    "photo.received": ("📷 Фото получены ({count} шт). Напиши, что с ними сделать.", "📷 Photos received ({count}). Tell me what to do with them.", "📷 已收到照片（{count} 张）。请说明要如何处理。"),
    "photo.received_one": ("Фото получено. Напиши, что с ним сделать.", "Photo received. Tell me what to do with it.", "已收到照片。请说明要如何处理。"),
    "photo.looking": ("🎨 Смотрю фото…", "🎨 Looking at the photo…", "🎨 正在查看照片…"),
    "photo.analysis_looking": ("⏳ Смотрю…", "⏳ Looking…", "⏳ 正在查看…"),
    "photo.default_question": ("Опиши, что на изображении, и дай полезные комментарии.", "Describe the image and give useful comments.", "描述图像并给出有用的评论。"),
    "photo.enhance": ("✨ Улучшить", "✨ Enhance", "✨ 提升"),
    "photo.remove_bg": ("🧹 Убрать фон", "🧹 Remove background", "🧹 移除背景"),
    "photo.tool_missing": ("Фото не найдено — пришли его заново (или прошло >30 мин)", "Photo not found — send it again (or more than 30 minutes have passed)", "未找到照片——请重新发送（或已超过 30 分钟）"),
    "photo.bg_working": ("🧹 Убираю фон…", "🧹 Removing the background…", "🧹 正在移除背景…"),
    "photo.up_working": ("✨ Улучшаю качество…", "✨ Enhancing quality…", "✨ 正在提升质量…"),
    "photo.bg_failed": ("🧹 Фон слишком пёстрый — вырезать без косяков не смогу.\nПопробуй фото с однотонным фоном или пришли это же фото в режиме 🖼 Картинка.", "🧹 The background is too busy for a clean cutout.\nTry a photo with a solid background or send it again in Image mode.", "🧹 背景过于复杂，无法干净地移除。\n请尝试纯色背景照片，或在“图像”模式下重新发送。"),
    "photo.bg_done": ("🧹 Фон убран — PNG с прозрачностью", "🧹 Background removed — transparent PNG", "🧹 已移除背景——透明 PNG"),
    "photo.up_done": ("✨ Готово: апскейл ×2 + детализация", "✨ Done: 2× upscale + detail enhancement", "✨ 完成：2 倍放大 + 细节增强"),
    "photo.prompt_building": ("📝 Составляю промпт", "📝 Building the prompt", "📝 正在构建提示"),
    "photo.draw": ("🎨 Рисую", "🎨 Drawing", "🎨 正在绘制"),
    "photo.image_prefix": ("Картинка: ", "Image: ", "图像："),
    "photo.generators_busy": ("🎨 Все генераторы картинок сейчас перегружены.\nПопробуй ещё раз через пару минут — обычно это помогает.", "🎨 All image generators are busy.\nTry again in a couple of minutes — that usually helps.", "🎨 所有图像生成器目前都很繁忙。\n请稍后再试——通常这样有效。"),
    "photo.draw_error": ("🎨 Что-то пошло не так при рисовании. Попробуй ещё раз — если повторится, нажми 🆕 Новый чат и отправь запрос заново.", "🎨 Something went wrong while drawing. Try again — if it repeats, start a 🆕 New chat and resend.", "🎨 绘制时出现问题。请重试——如果重复，请新建 🆕 聊天并重新发送。"),
    "photo.retry": ("🔍 Вторая попытка", "🔍 Second attempt", "🔍 第二次尝试"),
    "photo.analyzing": ("🔍 Анализирую фото", "🔍 Analyzing the photo", "🔍 正在分析照片"),
    "photo.busy_retry": ("🔍 Нейросети перегружены — попробую ещё раз сам через ~40 с…", "🔍 The AIs are busy — I’ll try again myself in ~40s…", "🔍 AI 目前很繁忙——我会在约 40 秒后自动重试…"),
    "photo.error": ("🔍 Что-то пошло не так с фото. Попробуй отправить его ещё раз.", "🔍 Something went wrong with the photo. Try sending it again.", "🔍 照片处理出现问题。请重新发送。"),
    "photo.retry_failed": ("🔍 Не получилось рассмотреть фото и со второй попытки.\nОтправь его ещё раз через пару минут.", "🔍 I still couldn’t examine the photo.\nSend it again in a couple of minutes.", "🔍 第二次尝试仍无法查看照片。\n请稍后重新发送。"),
    "voice.listening": ("🎙 Слушаю…", "🎙 Listening…", "🎙 正在聆听…"),
    "voice.recognizing": ("🎙 Распознаю речь", "🎙 Recognizing speech", "🎙 正在识别语音"),
    "voice.not_understood": ("🎙 Не разобрал речь — скажи ещё раз, чуть ближе к микрофону.", "🎙 I couldn’t understand — say it again a little closer to the microphone.", "🎙 没有听清——请靠近麦克风再说一次。"),
    "voice.said": ("🎙 Ты сказал: «{text}»", "🎙 You said: “{text}”", "🎙 你说：“{text}”"),
    "voice.unavailable": ("🎙 Распознавание речи недоступно — напиши запрос текстом.", "🎙 Speech recognition is unavailable — write your request as text.", "🎙 语音识别不可用——请以文字发送请求。"),
    "voice.failed": ("🎙 Не получилось разобрать речь. Попробуй ещё раз или напиши текстом.", "🎙 Could not recognize speech. Try again or write as text.", "🎙 无法识别语音。请重试或以文字发送。"),
    "voice.error": ("🎙 Что-то пошло не так с голосовым. Напиши запрос текстом — отвечу как обычно.", "🎙 Something went wrong with the voice message. Write as text and I’ll answer as usual.", "🎙 语音消息出现问题。请以文字发送——我会照常回复。"),
    "video.processing": ("🎬 Разбираю видео: кадры и аудио…", "🎬 Processing video frames and audio…", "🎬 正在分析视频画面和音频……"),
    "video.too_large": ("Видео больше 50 МБ или длиннее 5 минут. Пришли более короткий фрагмент.", "Video is over 50 MB or longer than 5 minutes. Send a shorter clip.", "视频超过 50 MB 或时长超过 5 分钟。请发送更短的片段。"),
    "video.no_frames": ("Не удалось извлечь кадры из видео. Попробуй другой файл.", "Could not extract video frames. Try another file.", "无法提取视频画面。请尝试其他文件。"),
    "video.default_question": ("Опиши видео: что происходит, какие люди, объекты, текст и события видны по кадрам.", "Describe the video: people, objects, visible text and events across the frames.", "描述视频：根据画面说明人物、物体、文字和事件。"),
    "video.no_audio": ("Аудиодорожка не распознана; анализируй только кадры.", "Audio was not recognized; analyze the frames only.", "未识别到音频；仅分析画面。"),
    "video.audio_unavailable": ("Аудио не распозналось; анализируй кадры и честно укажи это.", "Audio could not be transcribed; analyze the frames and say so honestly.", "音频无法识别；请分析画面并诚实说明。"),
    "video.analysis_prompt": (
        "Кадры видео идут по порядку (всего {count}). Проанализируй их как один видеоэпизод: "
        "что происходит, люди и объекты, изменения, видимый текст. Запрос пользователя: {question}\n"
        "Аудио транскрипт: {transcript}\n"
        "Если кадры или аудио не дают ответа, честно скажи, чего не хватает.",
        "The frames are in chronological order ({count} total). Analyze them as one video episode: "
        "what happens, people and objects, changes, and visible text. User request: {question}\n"
        "Audio transcript: {transcript}\n"
        "If the frames or audio do not provide an answer, honestly say what is missing.",
        "画面按时间顺序排列（共 {count} 张）。请将它们作为一个视频片段分析：发生什么、人物和物体、变化及可见文字。"
        "用户请求：{question}\n音频文本：{transcript}\n如果画面或音频无法给出答案，请诚实说明缺少什么。",
    ),
    "video.error": ("🎬 Не получилось разобрать видео. Пришли файл ещё раз или напиши запрос текстом.", "🎬 Could not process the video. Send the file again or write your request as text.", "🎬 视频处理失败。请重新发送文件或以文字描述请求。"),
    "prompt.empty": ("Пришли промпт текстом.", "Send the prompt as text.", "请以文字发送提示。"),
    "search.bridge": ("🔍 Это запрос в интернет.\nУ обычного Текста доступа к сети нет — честно признаю, вместо выдумок.\nИнтернет умеет 🤖 Агент: поищет, откроет источники, даст ссылки.", "🔍 This is a request for the internet.\nText mode has no web access — I’d rather say so than invent.\n🤖 Agent can search, open sources and provide links.", "🔍 这是网络请求。\n“文本”模式无法访问网络——我宁愿诚实说明，也不编造。\n🤖 智能体可以搜索、打开来源并提供链接。"),
    "search.to_agent": ("🤖 Передать агенту", "🤖 Hand off to Agent", "🤖 移交给智能体"),
    "search.without_agent": ("✏️ Ответить без интернета", "✏️ Answer without internet", "✏️ 不使用网络回答"),
    "error.provider_unconfigured": ("⚙️ Нейросеть ещё не подключена: админ не добавил API-ключ.", "⚙️ The AI is not connected: the admin has not added an API key.", "⚙️ AI 尚未连接：管理员尚未添加 API 密钥。"),
    "error.provider_busy": ("⏳ Все нейросети сейчас перегружены.\nОтправь запрос ещё раз через минуту — отвечу как обычно.", "⏳ All AIs are busy right now.\nSend your request again in a minute — I’ll answer as usual.", "⏳ 所有 AI 目前都很繁忙。\n请一分钟后重试——我会照常回复。"),
    "error.processing": ("⏳ Секунда тишины — сервис задумался.\nПопробуй отправить сообщение ещё раз.", "⏳ One quiet second — the service is thinking.\nTry sending the message again.", "⏳ 稍等片刻——服务正在思考。\n请重新发送消息。"),
    "fallback.unknown": ("Не понял. Выбери действие в меню — или пришли фото, опишу его:", "I didn’t understand. Choose an action in the menu — or send a photo and I’ll describe it:", "没明白。请在菜单选择操作——或发送照片，我会描述它："),
    "mini.private_chats": ("Личные чаты", "Private chats", "私人聊天"),
    "mini.open": ("Открыть мини-приложение", "Open mini-app", "打开小程序"),
    "mini.pin_text": (
        "Чат, история, файлы, сервисы и язык — в одном компактном окне.",
        "Chat, history, files, services and language in one compact window.",
        "在一个简洁窗口中聊天、查看历史、管理文件、服务和语言。",
    ),
    "mini.services_title": ("Подключённые сервисы", "Connected services", "已连接的服务"),
    "mini.services_note": (
        "Доступы подключаются в личном чате бота, чтобы ключи не попадали в мини-приложение.",
        "Access is connected in the bot’s private chat, so keys never enter the mini-app.",
        "在机器人私聊中连接访问权限，密钥不会进入小程序。",
    ),
    "mini.manage_bot": ("Открыть в боте", "Open in bot", "在机器人中打开"),
    "mini.files_title": ("Файлы агента", "Agent files", "智能体文件"),
    "mini.files_note": ("Файлы, созданные агентом.", "Files created by the agent.", "代理创建的文件。"),
    "mini.download_all": ("Скачать всё", "Download all", "下载全部"),
    "mini.open_site": ("Открыть сайт", "Open site", "打开网站"),
    "mini.empty_files": ("Папка пуста", "Folder is empty", "文件夹为空"),
    "mini.file_size": ("{size} КБ", "{size} KB", "{size} KB"),
    "mini.sections": ("Разделы", "Sections", "部分"),
    "mini.opening": ("Открываю чаты…", "Opening chats…", "正在打开聊天…"),
    "mini.subtitle": ("Личные чаты и память", "Private chats and memory", "私人聊天与记忆"),
    "mini.open_history": (
        "Открой мини-приложение из закреплённого сообщения ARMANI AI в Telegram.",
        "Open the mini-app from the pinned ARMANI AI message in Telegram.",
        "请从 Telegram 中置顶的 ARMANI AI 消息打开小程序。",
    ),
    "mini.auth_error": ("Не удалось открыть: подпись Telegram не прошла.", "Could not open: Telegram signature verification failed.", "无法打开：Telegram 签名验证失败。"),
    "mini.network": ("Сеть: попробуй ещё раз", "Network: try again", "网络错误：请重试"),
    "mini.bot_now": ("Бот теперь в чате: {title}", "Bot is now in chat: {title}", "机器人现在在聊天：{title}"),
    "mini.send_failed": ("Не вышло", "Could not send", "发送失败"),
    "mini.too_fast": ("Слишком быстро — секунду.", "Too fast — wait a second.", "操作过快——请稍等一秒。"),
    "chat.image_alt": ("картинка", "image", "图像"),
    "mini.last_chat": ("Последний чат удалить нельзя.", "The last chat cannot be deleted.", "不能删除最后一个聊天。"),
    "mini.memory_too_long": ("Память не должна превышать 2000 символов.", "Memory must not exceed 2000 characters.", "记忆不能超过 2000 个字符。"),
    "mini.expired": (
        "Ссылка устарела. Открой мини-приложение из закреплённого сообщения ARMANI AI.",
        "This link expired. Open the mini-app from the pinned ARMANI AI message.",
        "链接已过期。请从置顶的 ARMANI AI 消息重新打开小程序。",
    ),
    "mini.not_found": ("Чат не найден", "Chat not found", "未找到聊天"),
    "mini.empty": ("Чат пуст", "Chat is empty", "聊天为空"),
    "admin.users.title": ("👥 <b>Пользователи: {total}</b>", "👥 <b>Users: {total}</b>", "👥 <b>用户：{total}</b>"),
    "admin.users.open": ("▸ Доступ открыт: {open} · страница {page}/{pages}", "▸ Access open: {open} · page {page}/{pages}", "▸ 已开放访问：{open} · 第 {page}/{pages} 页"),
    "admin.users.empty": ("На этой странице пользователей нет.", "No users on this page.", "本页没有用户。"),
    "admin.users.name_missing": ("Имя не указано", "Name not provided", "未提供姓名"),
    "admin.users.username_missing": ("username не указан", "username not provided", "未提供 username"),
    "admin.users.admin": ("админ", "admin", "管理员"),
    "admin.users.open_status": ("доступ открыт", "access open", "访问已开放"),
    "admin.users.closed_status": ("доступ закрыт", "access closed", "访问已关闭"),
    "admin.users.footer": ("\nОтключить: /deny ID · Открыть: /allow ID", "\nDisable: /deny ID · Open: /allow ID", "\n停用：/deny ID · 开放：/allow ID"),
    "admin.users.next": ("Следующая страница: /users {page}", "Next page: /users {page}", "下一页：/users {page}"),
    "admin.users.no_page": ("Страницы {page} нет. Всего страниц: {pages}.", "Page {page} does not exist. Total pages: {pages}.", "第 {page} 页不存在。共 {pages} 页。"),
    "admin.users.format": ("Формат: <code>/users</code> или <code>/users номер_страницы</code>", "Format: <code>/users</code> or <code>/users page_number</code>", "格式：<code>/users</code> 或 <code>/users 页码</code>"),
    "admin.user_not_found": ("Пользователь не найден.", "User not found.", "未找到用户。"),
    "admin.allow_format": ("Формат: <code>/allow id_пользователя</code> — открывает доступ.", "Format: <code>/allow user_id</code> — opens access.", "格式：<code>/allow 用户 ID</code>——开放访问。"),
    "admin.access_opened": ("✓ Доступ открыт: <b>{id}</b>", "✓ Access opened: <b>{id}</b>", "✓ 已开放访问：<b>{id}</b>"),
    "admin.deny_format": ("Формат: <code>/deny id_пользователя</code> — закрывает доступ (история сохраняется).", "Format: <code>/deny user_id</code> — closes access (history is kept).", "格式：<code>/deny 用户 ID</code>——关闭访问（历史记录保留）。"),
    "admin.access_closed": ("✓ Доступ закрыт: <b>{id}</b>", "✓ Access closed: <b>{id}</b>", "✓ 已关闭访问：<b>{id}</b>"),
    "admin.list_empty": ("Список пуст.", "The list is empty.", "列表为空。"),
    "admin.who_title": ("👥 <b>Доступ открыт ({count}):</b>", "👥 <b>Access open ({count}):</b>", "👥 <b>已开放访问（{count}）：</b>"),
    "admin.who_footer": ("\nНовая одноразовая ссылка: /invite\nЗакрыть доступ: /deny id", "\nNew one-time link: /invite\nClose access: /deny id", "\n新一次性链接：/invite\n关闭访问：/deny id"),
    "common.not_found": ("Не найдено", "Not found", "未找到"),
    "common.empty": ("пусто", "empty", "空"),
    "common.code": ("код", "code", "代码"),
    "common.kb": ("КБ", "KB", "KB"),
    "common.byte": ("Б", "B", "B"),
    "common.task_missing": ("Задача не найдена — напиши её заново", "Task not found — write it again", "未找到任务——请重新输入"),
})

_TRANSLATIONS.update({
    "agent.provider_fallback": (
        "🔀 Провайдер {provider} недоступен — переключаюсь на резервный",
        "🔀 Provider {provider} is unavailable — switching to a fallback",
        "🔀 提供商 {provider} 不可用——正在切换到备用提供商",
    ),
    "agent.code_via_files": (
        "🛠 Код выдан текстом — применяю через files",
        "🛠 Code was returned as text — applying it through files",
        "🛠 代码以文本形式返回——正在通过 files 应用",
    ),
    "agent.tool_step": (
        "{call} → {result}… ({seconds} с)",
        "{call} → {result}… ({seconds}s)",
        "{call} → {result}…（{seconds} 秒）",
    ),
    "agent.request_prefix": ("🤖 Агент: ", "🤖 Agent: ", "🤖 智能体："),
    "agent.sources_not_found": (
        "источников не нашёл (честный итог)",
        "no sources found (honest result)",
        "未找到来源（诚实的结果）",
    ),
    "agent.answer_format": (
        "ФИНАЛЬНЫЙ ФОРМАТ АГЕНТА (обязательно): всегда начинай с «1. Выполнено», затем «2. Результат». "
        "Раздел «3. Источники» добавляй только при наличии реальных источников. "
        "Не показывай внутренние ошибки, не выдумывай выполненные действия и не повторяй один результат несколькими блоками. "
        "Итог должен быть грамотным и аккуратным: без ошибок написания, лишних знаков, обрывков и несуразицы. "
        "Логично распределяй ответ по абзацам или пунктам и понятно объясняй результат без повторов.",
        "AGENT FINAL FORMAT (required): always start with '1. Completed', then '2. Result'. "
        "Add '3. Sources' only when real sources exist. Do not expose internal errors, invent actions, "
        "or repeat one result in several blocks. "
        "The final answer must be well-written and tidy: no spelling mistakes, stray characters, fragments, or nonsense. "
        "Organize it clearly into paragraphs or points and explain the result without repetition.",
        "智能体最终格式（必须）：始终先写“1. 已完成”，再写“2. 结果”。只有存在真实来源时才添加“3. 来源”。"
        "不要显示内部错误、不要编造已执行操作，也不要用多个块重复同一个结果。"
        "最终回答必须文法正确、格式整洁：不得出现拼写错误、多余符号、残句或无意义内容。"
        "按段落或要点清晰组织回答，清楚解释结果，避免重复。",
    ),
    "agent.final_failed": (
        "Не смог сформировать итог — попробуй переформулировать задачу или разбить её.",
        "I couldn’t produce a final result — try rephrasing or splitting the task.",
        "无法生成最终结果——请重新描述任务或将其拆分。",
    ),
    "chat.default_name": ("Чат", "Chat", "聊天"),
    "chat.default_title": ("Мой чат", "My chat", "我的聊天"),
    "history.agent_marker": ("[Агент]", "[Agent]", "[智能体]"),
    "history.photo_marker": ("[Фото]", "[Photo]", "[照片]"),
    "history.photo_with_id": ("[Фото:{id}]", "[Photo:{id}]", "[照片:{id}]"),
    "history.image_with_id": ("[Картинка:{id}]", "[Image:{id}]", "[图像:{id}]"),
    "history.document_marker": ("[Документ: {name}]", "[Document: {name}]", "[文档：{name}]"),
    "chat.autoname_prompt": (
        "Придумай очень короткое и точное название для этого диалога (2–4 слова). "
        "Только название: без кавычек и точки в конце. Первое сообщение пользователя: {prompt}",
        "Come up with a very short, precise title for this conversation (2–4 words). "
        "Return only the title, with no quotes and no full stop at the end. "
        "The user's first message: {prompt}",
        "为这个对话起一个非常简短、准确的名称（2–4 个词）。只返回名称，不要引号，结尾不要加句号。"
        "用户的第一条消息：{prompt}",
    ),
    "export.empty": (
        "Чат пуст — экспортировать нечего. Напиши что-нибудь сначала.",
        "The chat is empty — there is nothing to export. Write something first.",
        "聊天为空——没有可导出的内容。请先发一条消息。",
    ),
    "export.chat_title": (
        "ARMANI AI — чат «{title}»",
        "ARMANI AI — chat “{title}”",
        "ARMANI AI——聊天“{title}”",
    ),
    "export.empty_chat": ("Чат пуст", "Chat is empty", "聊天为空"),
    "export.subtitle": (
        "ARMANI AI · {count} сообщений · экспорт из Telegram",
        "ARMANI AI · {count} messages · exported from Telegram",
        "ARMANI AI · {count} 条消息 · 从 Telegram 导出",
    ),
    "export.caption": (
        "📜 Экспорт чата «{name}» — открой в браузере и поделись",
        "📜 Chat export “{name}” — open it in a browser and share",
        "📜 聊天“{name}”已导出——请在浏览器中打开并分享",
    ),
    "common.key_missing": ("не задан", "not set", "未设置"),
    "common.disabled": ("выключен", "disabled", "已禁用"),
    "common.unavailable": ("недоступен", "unavailable", "不可用"),
    "common.connected": ("подключён", "connected", "已连接"),
    "common.document": ("документ", "document", "文档"),
    "document.too_large": (
        "Файл больше 10 МБ — не потяну. Пришли поменьше.",
        "The file is larger than 10 MB — send a smaller one.",
        "文件超过 10 MB——请发送较小的文件。",
    ),
    "document.reading": ("📄 Читаю документ…", "📄 Reading the document…", "📄 正在读取文档…"),
    "document.unsupported": (
        "✕ Формат «{extension}» пока не поддерживаю. Поддерживаю: PDF, DOCX, TXT, CSV, MD, код и конфиги.",
        "✕ I don’t support “{extension}” yet. Supported: PDF, DOCX, TXT, CSV, MD, code and config files.",
        "✕ 暂不支持“{extension}”格式。支持 PDF、DOCX、TXT、CSV、MD、代码和配置文件。",
    ),
    "document.read_status": (
        "📄 <b>{name}</b> прочитан ({size} КБ текста)\n⏳ Анализирую…",
        "📄 <b>{name}</b> read ({size} KB of text)\n⏳ Analyzing…",
        "📄 已读取 <b>{name}</b>（{size} KB 文本）\n⏳ 正在分析…",
    ),
    "document.default_question": (
        "Кратко: что это за документ, структура и главные пункты.",
        "Briefly: what is this document, what is its structure, and what are its main points?",
        "简要说明：这份文档是什么、结构如何，以及主要有哪些要点？",
    ),
    "document.chat_prompt": (
        "Документ «{name}»:\n\n{text}\n\nВопрос пользователя: {question}",
        "Document “{name}”:\n\n{text}\n\nUser's question: {question}",
        "文档“{name}”：\n\n{text}\n\n用户问题：{question}",
    ),
    "document.saved": (
        "✓ Документ сохранён (id {id}) — агент может читать его по запросу. "
        "Задай вопрос по нему следующим сообщением или напиши агенту.",
        "✓ Document saved (id {id}) — the agent can read it on request. "
        "Ask about it in your next message or write to the agent.",
        "✓ 文档已保存（ID {id}）——代理可按需读取。\n请在下一条消息中询问文档，或直接联系代理。",
    ),
    "admin.stats": (
        "📊 <b>Статистика ARMANI AI</b>\n\n"
        "▸ Пользователей: <b>{users}</b> (сегодня +{users_today})\n"
        "▸ Чатов создано: <b>{chats}</b>\n"
        "▸ Сообщений в истории: <b>{messages}</b>\n"
        "▸ Длинных ответов (мини-ап): <b>{long_answers}</b>",
        "📊 <b>ARMANI AI statistics</b>\n\n"
        "▸ Users: <b>{users}</b> (today +{users_today})\n"
        "▸ Chats created: <b>{chats}</b>\n"
        "▸ Messages in history: <b>{messages}</b>\n"
        "▸ Long answers (mini-app): <b>{long_answers}</b>",
        "📊 <b>ARMANI AI 统计</b>\n\n"
        "▸ 用户：<b>{users}</b>（今日 +{users_today}）\n"
        "▸ 已创建聊天：<b>{chats}</b>\n"
        "▸ 历史记录消息：<b>{messages}</b>\n"
        "▸ 长回复（小程序）：<b>{long_answers}</b>",
    ),
    "admin.user_format": ("Формат: <code>/user id_пользователя</code>", "Format: <code>/user user_id</code>", "格式：<code>/user 用户 ID</code>"),
    "admin.user_info": (
        "👤 <b>Юзер {id}</b>\n▸ С нами с: {created}\n▸ Модель: <b>{model}</b>\n"
        "▸ Текущий чат: {chat}\n▸ Чатов: {chats} · сообщений: {messages}",
        "👤 <b>User {id}</b>\n▸ Joined: {created}\n▸ Model: <b>{model}</b>\n"
        "▸ Current chat: {chat}\n▸ Chats: {chats} · messages: {messages}",
        "👤 <b>用户 {id}</b>\n▸ 加入时间：{created}\n▸ 模型：<b>{model}</b>\n"
        "▸ 当前聊天：{chat}\n▸ 聊天：{chats} · 消息：{messages}",
    ),
    "admin.broadcast_format": (
        "Формат: <code>/broadcast текст рассылки</code>\nСообщение уйдёт всем пользователям бота.",
        "Format: <code>/broadcast message</code>\nThe message will go to all bot users.",
        "格式：<code>/broadcast 消息</code>\n消息将发送给所有机器人用户。",
    ),
    "admin.broadcast_started": ("📣 Рассылка на {count} пользователей…", "📣 Broadcasting to {count} users…", "📣 正在向 {count} 位用户发送……"),
    "admin.broadcast_done": (
        "✓ Рассылка завершена: доставлено <b>{ok}</b>, не доставлено <b>{fail}</b>.",
        "✓ Broadcast complete: delivered <b>{ok}</b>, failed <b>{fail}</b>.",
        "✓ 发送完成：成功 <b>{ok}</b>，失败 <b>{fail}</b>。",
    ),
    "admin.sys": (
        "🛠 <b>Состояние систем</b>\n\n▸ Движок текста: <b>{engine}</b>\n"
        "▸ Ключ текста: <code>{key}</code>\n▸ Картинка (осн. канал): {image}\n"
        "▸ Мини-ап: {miniapp}\n▸ База: <code>{db}</code>\n▸ Уровни: {tiers}\n▸ Админы: {admins}",
        "🛠 <b>System status</b>\n\n▸ Text engine: <b>{engine}</b>\n"
        "▸ Text key: <code>{key}</code>\n▸ Image (main channel): {image}\n"
        "▸ Mini-app: {miniapp}\n▸ Database: <code>{db}</code>\n▸ Tiers: {tiers}\n▸ Admins: {admins}",
        "🛠 <b>系统状态</b>\n\n▸ 文本引擎：<b>{engine}</b>\n"
        "▸ 文本密钥：<code>{key}</code>\n▸ 图像（主通道）：{image}\n"
        "▸ 小程序：{miniapp}\n▸ 数据库：<code>{db}</code>\n▸ 级别：{tiers}\n▸ 管理员：{admins}",
    ),
    "admin.sys_image_active": ("FLUX.2 активен", "FLUX.2 active", "FLUX.2 已激活"),
    "admin.admin_only": (
        "Эта команда доступна только администратору.",
        "This command is available only to administrators.",
        "此命令仅管理员可用。",
    ),
    "admin.keys_error": (
        "Не удалось сформировать отчёт /keys. Проверьте логи бота.",
        "Could not build the /keys report. Check the bot logs.",
        "无法生成 /keys 报告，请检查机器人日志。",
    ),
    "admin.tokens": (
        "🎟 <b>Токены нейросети</b>\n\n▸ Остаток (оценка): <b>~{left}</b> из {pack}\n"
        "▸ Потрачено ботом: ~{used} ({pct}%)\n"
        "▸ Счётчик считает usage из ответов API (с 18.12).\n"
        "▸ Точный остаток: слово «остаток» в чате заказа 66431490177 на Маркете.\n"
        "Сверил? Внеси: <code>/settokens точное_число</code>",
        "🎟 <b>AI tokens</b>\n\n▸ Remaining (estimate): <b>~{left}</b> of {pack}\n"
        "▸ Used by the bot: ~{used} ({pct}%)\n"
        "▸ The counter uses usage from API responses (since Dec 18).\n"
        "▸ For the exact balance, ask for “remaining” in order 66431490177 on Market.\n"
        "Checked? Set it with: <code>/settokens exact_number</code>",
        "🎟 <b>AI 令牌</b>\n\n▸ 剩余（估算）：<b>~{left}</b>/ {pack}\n"
        "▸ 机器人已用：~{used}（{pct}%）\n"
        "▸ 计数器根据 API 响应中的用量统计（自 12 月 18 日）。\n"
        "▸ 如需精确余额，请在 Market订单 66431490177 的聊天中询问“剩余”。\n"
        "核对后请设置：<code>/settokens 精确数字</code>",
    ),
    "admin.settokens_format": (
        "Формат: <code>/settokens 4200000</code> — вносит точный остаток "
        "(узнай словом «остаток» в чате заказа на Маркете).",
        "Format: <code>/settokens 4200000</code> — sets the exact balance "
        "(ask for “remaining” in your Market order chat).",
        "格式：<code>/settokens 4200000</code>——设置精确余额"
        "（在 Market 订单聊天中询问“剩余”）。",
    ),
    "admin.settokens_done": ("✓ Остаток зафиксирован: <b>{count}</b> токенов.", "✓ Balance saved: <b>{count}</b> tokens.", "✓ 已保存余额：<b>{count}</b> 令牌。"),
    "admin.fixed_routes": (
        "ℹ️ Flash, Neon и Carbon используют фиксированные маршруты без fallback. "
        "<code>/addkey</code> меняет только проверенный ключ; <code>/addapi</code> и "
        "<code>/setmodel</code> работают с архивом. Для смены провайдера или модели "
        "обнови Railway <code>CHEAPTOKEN_*</code> / <code>TEXT_API_BASE</code>.",
        "ℹ️ Flash, Neon and Carbon use fixed routes without fallback. "
        "<code>/addkey</code> changes only a verified key; <code>/addapi</code> and "
        "<code>/setmodel</code> affect the archive. To change a provider or model, "
        "update Railway <code>CHEAPTOKEN_*</code> / <code>TEXT_API_BASE</code>.",
        "ℹ️ Flash、Neon 和 Carbon 使用固定路由，无备选。<code>/addkey</code> 只更换已验证的密钥；"
        "<code>/addapi</code> 和 <code>/setmodel</code>仅影响归档。如需更换提供商或模型，请更新 "
        "Railway <code>CHEAPTOKEN_*</code> / <code>TEXT_API_BASE</code>。",
    ),
    "admin.addapi_format": (
        "Формат: <code>/addapi base ключ модель [имя]</code>\n"
        "Проверяет провайдера и сохраняет его в архиве. Фиксированные маршруты "
        "Flash/Neon/Carbon не меняются. Активные маршруты задаются в Railway env.\n"
        "Архив: /apis · удалить: <code>/delapi имя</code>",
        "Format: <code>/addapi base key model [name]</code>\n"
        "Tests the provider and saves it in the archive. Fixed Flash/Neon/Carbon "
        "routes are unchanged; active routes are set in Railway env.\n"
        "Archive: /apis · delete: <code>/delapi name</code>",
        "格式：<code>/addapi base 密钥 模型 [名称]</code>\n"
        "测试提供商并保存到归档。固定 Flash/Neon/Carbon 路由不变，活动路由在 Railway 环境变量中配置。\n"
        "归档：/apis · 删除：<code>/delapi 名称</code>",
    ),
    "admin.base_invalid": ("✕ base должен начинаться с http(s)://", "✕ base must start with http(s)://", "✕ base 必须以 http(s):// 开头"),
    "admin.checking_provider": ("⏳ Проверяю провайдера тестовым запросом…", "⏳ Testing the provider…", "⏳ 正在测试提供商……"),
    "admin.provider_error": ("✕ Провайдер не отвечает: {error}", "✕ Provider is not responding: {error}", "✕ 提供商无响应：{error}"),
    "admin.provider_added": (
        "✓ Провайдер <b>{label}</b> проверен и сохранён в архиве: «{answer}»\n"
        "▸ Модель <code>{model}</code>\n"
        "▸ Фиксированные маршруты Flash/Neon/Carbon не изменены.",
        "✓ Provider <b>{label}</b> tested and archived: “{answer}”\n"
        "▸ Model <code>{model}</code>\n"
        "▸ Fixed Flash/Neon/Carbon routes are unchanged.",
        "✓ 已测试并归档提供商 <b>{label}</b>：“{answer}”\n"
        "▸ 模型 <code>{model}</code>\n"
        "▸ 固定 Flash/Neon/Carbon 路由未更改。",
    ),
    "admin.provider_missing": ("✕ Провайдер «{label}» не найден. Список: /apis", "✕ Provider “{label}” not found. List: /apis", "✕ 未找到提供商“{label}”。列表：/apis"),
    "admin.provider_deleted": (
        "✓ Провайдер «{label}» удалён из архива; фиксированные маршруты не изменены.",
        "✓ Provider “{label}” removed from the archive; fixed routes are unchanged.",
        "✓ 已从归档中删除提供商“{label}”；固定路由未更改。",
    ),
    "admin.setmodel_format": (
        "Формат архива: <code>/setmodel имя tier модель</code> (tier: flash/neon/carbon). Фиксированные маршруты не меняются.",
        "Archive format: <code>/setmodel name tier model</code> (tier: flash/neon/carbon). Fixed routes are unchanged.",
        "归档格式：<code>/setmodel 名称 级别 模型</code>（级别：flash/neon/carbon）。固定路由不变。",
    ),
    "admin.tier_invalid": ("✕ tier должен быть flash, neon или carbon", "✕ tier must be flash, neon or carbon", "✕ 级别必须为 flash、neon 或 carbon"),
    "admin.model_updated": (
        "✓ Архив {label} · {tier} → <code>{model}</code>\nМодели архива: {models}\nФиксированные маршруты не изменены.",
        "✓ Archived {label} · {tier} → <code>{model}</code>\nArchived models: {models}\nFixed routes are unchanged.",
        "✓ 已归档 {label} · {tier} → <code>{model}</code>\n归档模型：{models}\n固定路由未更改。",
    ),
    "admin.delapi_format": ("Формат: <code>/delapi имя</code> (список имён: /apis)", "Format: <code>/delapi name</code> (names: /apis)", "格式：<code>/delapi 名称</code>（名称列表：/apis）"),
    "admin.invite": (
        "🎟 <b>Одноразовая ссылка-приглашение</b>\n\n<code>https://t.me/ai_gemi_superbot?start={code}</code>\n\n"
        "▸ Сработает для первого, кто её откроет\n"
        "▸ Сгенерируешь новую — эта погаснет (если не использована)\n"
        "▸ Вечный код (для себя): <code>/start {master}</code>",
        "🎟 <b>One-time invitation link</b>\n\n<code>https://t.me/ai_gemi_superbot?start={code}</code>\n\n"
        "▸ Works for the first person who opens it\n"
        "▸ Generate a new one and this link expires if unused\n"
        "▸ Permanent code (for yourself): <code>/start {master}</code>",
        "🎟 <b>一次性邀请链接</b>\n\n<code>https://t.me/ai_gemi_superbot?start={code}</code>\n\n"
        "▸ 第一个打开链接的人可用\n"
        "▸ 生成新链接后，此链接若未使用则失效\n"
        "▸ 永久代码（仅自己使用）：<code>/start {master}</code>",
    ),
    "admin.addkey_format": (
        "Формат: <code>/addkey новый_ключ [neon|cheaptoken]</code>\n"
        "Без параметра — Neon; ключ <code>sk-ct-…</code> относится к CheapToken. "
        "Для CheapToken проверяются Flash и Carbon. Ключ сохраняется только после "
        "успешного теста; провайдеры и модели не меняются. Существующий ключ можно "
        "использовать повторно.",
        "Format: <code>/addkey new_key [neon|cheaptoken]</code>\n"
        "Without a target it uses Neon; an <code>sk-ct-…</code> key belongs to "
        "CheapToken. CheapToken keys are tested on Flash and Carbon. The key is "
        "saved only after a successful test; providers and models never change. "
        "An existing key can be reused.",
        "格式：<code>/addkey 新密钥 [neon|cheaptoken]</code>\n"
        "未指定目标时使用 Neon；<code>sk-ct-…</code> 属于 CheapToken。CheapToken 密钥会同时测试 "
        "Flash 和 Carbon。仅测试成功后保存，提供商和模型不会改变。可重复使用已有密钥。",
    ),
    "admin.checking_key": ("⏳ Проверяю ключ тестовым запросом…", "⏳ Testing the key…", "⏳ 正在测试密钥……"),
    "admin.key_replaced": ("✓ Ключ заменён и работает. Ответ модели: «{answer}»", "✓ Key replaced and working. Model answer: “{answer}”", "✓ 密钥已替换并正常工作。模型回复：“{answer}”"),
    "admin.key_replaced_fixed": (
        "✓ Ключ <b>{target}</b> проверен и сохранён. Фиксированные модели и маршруты не изменены. Ответ: «{answer}»",
        "✓ <b>{target}</b> key verified and saved. Fixed models and routes are unchanged. Answer: “{answer}”",
        "✓ <b>{target}</b> 密钥已验证并保存。固定模型和路由未更改。回复：“{answer}”",
    ),
    "admin.provider_ping": ("пинг", "ping", "测试"),
    "admin.key_test_prompt": (
        "Ответь одним словом: работает?",
        "Answer with one word: is it working?",
        "只用一个词回答：是否正常？",
    ),
    "admin.key_failed": ("✕ Новый ключ не работает ({error}). Старый возвращён.", "✕ The new key does not work ({error}). The old key was restored.", "✕ 新密钥不可用（{error}）。已恢复旧密钥。"),
})


_TRANSLATIONS.update({
    "services.title": ("🔗 <b>Привязанные сервисы</b>", "🔗 <b>Connected services</b>", "🔗 <b>已连接的服务</b>"),
    "services.intro": (
        "Агент использует эти аккаунты самостоятельно при выполнении задач.",
        "The agent uses these accounts itself when completing tasks.",
        "代理会在完成任务时自行使用这些账户。",
    ),
    "services.linked": ("Сейчас привязано: <b>{count}</b>", "Currently connected: <b>{count}</b>", "当前已连接：<b>{count}</b>"),
    "services.github": ("› 🐙 GitHub — репозитории, файлы, коммиты", "› 🐙 GitHub — repositories, files, commits", "› 🐙 GitHub——仓库、文件和提交"),
    "services.gmail": ("› 📧 Gmail — чтение, поиск и отправка писем", "› 📧 Gmail — read, search and send email", "› 📧 Gmail——读取、搜索和发送邮件"),
    "services.drive": ("› 📁 Google Drive — файлы в твою папку", "› 📁 Google Drive — files in your folder", "› 📁 Google Drive——文件保存到你的文件夹"),
    "services.choose": ("<i>Выбери сервис:</i>", "<i>Choose a service:</i>", "<i>选择服务：</i>"),
    "services.soon": ("Скоро — следи за обновлениями", "Coming soon — stay tuned", "即将推出——请保持关注"),
    "services.linked_status": ("привязан", "connected", "已连接"),
    "services.unlinked_status": ("привязать", "connect", "连接"),
    "service.send_value": (
        "(просто пришли значение следующим сообщением, /cancel — отмена)",
        "(just send the value in your next message; /cancel to cancel)",
        "（直接在下一条消息中发送该值，/cancel 取消）",
    ),
    "service.google_title": ("📁 <b>Google Drive — подключение в одно нажатие</b>", "📁 <b>Google Drive — one-click connection</b>", "📁 <b>Google Drive——一键连接</b>"),
    "service.google_help": (
        "Нажми «Войти через Google» → выбери аккаунт → «Разрешить». Всё.\n\n"
        "⚠️ Если Google покажет «Приложение не проверено»: жми\n"
        "«Дополнительные настройки» → «Перейти на страницу приложения (небезопасно)».\n"
        "Это твоё же приложение — экран появится, пока Google не проверит его (до 1 мин в консоли).\n\n"
        "На Диске появится папка <b>ARMANI</b> — туда агент будет класть файлы.",
        "Tap “Sign in with Google” → choose an account → “Allow”. That’s all.\n\n"
        "⚠️ If Google shows “Unverified app”: tap\n"
        "“Advanced” → “Go to [app name] (unsafe)”.\n"
        "This is your own app. The warning appears until Google finishes checking it (up to 1 minute in Console).\n\n"
        "A folder named <b>ARMANI</b> will appear on Drive — the agent will save files there.",
        "点击“使用 Google 登录”→选择账户→“允许”。即可完成。\n\n"
        "⚠️ 如果 Google 显示“未验证的应用”：点击\n"
        "“高级”→“前往[应用名称]（不安全）”。\n"
        "这是你自己的应用，警告会在 Google 完成检查后消失（控制台中可能需要 1 分钟）。\n\n"
        "Drive 中会出现 <b>ARMANI</b> 文件夹，代理会将文件保存到其中。",
    ),
    "service.google_login": ("🔗 Войти через Google", "🔗 Sign in with Google", "🔗 使用 Google 登录"),
    "service.google_other": ("🛠 Другой способ (сервисный аккаунт)", "🛠 Another method (service account)", "🛠 其他方法（服务账户）"),
    "service.github_desc": (
        "<b>Как получить токен (2 минуты):</b>\n"
        "1. Открой ссылку — страница «Generate new token» откроется уже с нужным доступом (repo) и названием:\n"
        "https://github.com/settings/tokens/new?scopes=repo&amp;description=ARMANI%20AI\n"
        "2. Прокрути вниз → зелёная кнопка <b>Generate token</b>\n"
        "3. Скопируй токен (вида <code>ghp_...</code>) и пришли его следующим сообщением.\n\n"
        "/cancel — отмена",
        "<b>How to get a token (2 minutes):</b>\n"
        "1. Open the link. The “Generate new token” page will already have the required repo access and a name:\n"
        "https://github.com/settings/tokens/new?scopes=repo&amp;description=ARMANI%20AI\n"
        "2. Scroll down and click the green <b>Generate token</b> button.\n"
        "3. Copy the token (for example <code>ghp_...</code>) and send it in your next message.\n\n"
        "/cancel — cancel",
        "<b>如何获取令牌（约 2 分钟）：</b>\n"
        "1. 打开链接。“Generate new token”页面已包含所需的 repo 权限和名称：\n"
        "https://github.com/settings/tokens/new?scopes=repo&amp;description=ARMANI%20AI\n"
        "2. 向下滚动，点击绿色的 <b>Generate token</b> 按钮。\n"
        "3. 复制令牌（例如 <code>ghp_...</code>），然后在下一条消息中发送。\n\n"
        "/cancel — 取消",
    ),
    "service.gmail_desc": (
        "<b>Как привязать Gmail (3 шага):</b>\n\n"
        "1️⃣ Включи двухэтапную аутентификацию, если ещё выключена:\n"
        "https://myaccount.google.com/security\n\n"
        "2️⃣ Открой страницу «Пароли приложений» (без 2FA она не откроется):\n"
        "https://myaccount.google.com/apppasswords\n"
        "Введи название (например ARMANI) → <b>Создать</b>. Google покажет пароль: "
        "16 символов четырьмя группами вида <code>abcd efgh ijkl mnop</code>. "
        "Страницу не закрывай — пароль понадобится на следующем шаге.\n\n"
        "3️⃣ Пришли сюда свой Gmail-адрес (например <code>ivan@gmail.com</code>) — "
        "после этого спрошу сам пароль и проверю вход.\n\n"
        "/cancel — отмена",
        "<b>How to connect Gmail (3 steps):</b>\n\n"
        "1️⃣ Enable two-step verification if it is not already enabled:\n"
        "https://myaccount.google.com/security\n\n"
        "2️⃣ Open “App passwords” (2FA is required):\n"
        "https://myaccount.google.com/apppasswords\n"
        "Enter a name (for example ARMANI) and tap <b>Create</b>. Google will show a 16-character password "
        "in four groups, such as <code>abcd efgh ijkl mnop</code>. Keep this page open — you will need the password next.\n\n"
        "3️⃣ Send your Gmail address here (for example <code>ivan@gmail.com</code>). "
        "I will then ask for the password and verify the sign-in.\n\n"
        "/cancel — cancel",
        "<b>如何连接 Gmail（3 步）：</b>\n\n"
        "1️⃣ 如果尚未启用，请开启两步验证：\n"
        "https://myaccount.google.com/security\n\n"
        "2️⃣ 打开“应用专用密码”（需要两步验证）：\n"
        "https://myaccount.google.com/apppasswords\n"
        "输入名称（例如 ARMANI）并点击 <b>创建</b>。Google 会显示由四组字符组成的 16 位密码，"
        "例如 <code>abcd efgh ijkl mnop</code>。请保持此页面打开——下一步需要该密码。\n\n"
        "3️⃣ 在这里发送你的 Gmail 地址（例如 <code>ivan@gmail.com</code>）。"
        "随后我会要求你发送密码并验证登录。\n\n"
        "/cancel — 取消",
    ),
    "service.gdrive_desc": (
        "<b>Как привязать Google Drive (~5 минут, один раз):</b>\n\n"
        "1️⃣ Создай проект в Google Cloud (бесплатно):\n"
        "https://console.cloud.google.com/projectcreate\n"
        "Назови как угодно, например <code>armani-bot</code>.\n\n"
        "2️⃣ Включи Drive API (кнопка «Включить»):\n"
        "https://console.cloud.google.com/apis/library/drive.googleapis.com\n\n"
        "3️⃣ Создай сервисный аккаунт и ключ:\n"
        "https://console.cloud.google.com/iam-admin/serviceaccounts\n"
        "→ <b>+ Создать сервисный аккаунт</b> → имя <code>armani</code> → Готово\n"
        "→ открой его → вкладка <b>Ключи</b> → <b>Добавить ключ</b> → <b>JSON</b> → "
        "скачается файл <code>.json</code>\n\n"
        "📎 <b>Пришли мне этот JSON-файл документом</b> (скрепка → Файл) — дальше я всё скажу сам.",
        "<b>How to connect Google Drive (about 5 minutes, once):</b>\n\n"
        "1️⃣ Create a project in Google Cloud (free):\n"
        "https://console.cloud.google.com/projectcreate\n"
        "Give it any name, for example <code>armani-bot</code>.\n\n"
        "2️⃣ Enable the Drive API (click <b>Enable</b>):\n"
        "https://console.cloud.google.com/apis/library/drive.googleapis.com\n\n"
        "3️⃣ Create a service account and key:\n"
        "https://console.cloud.google.com/iam-admin/serviceaccounts\n"
        "→ <b>+ Create service account</b> → name it <code>armani</code> → Done\n"
        "→ open it → <b>Keys</b> → <b>Add key</b> → <b>JSON</b> → a <code>.json</code> file will download.\n\n"
        "📎 <b>Send me this JSON file as a document</b> (paperclip → File) — I will guide you through the rest.",
        "<b>如何连接 Google Drive（约 5 分钟，仅需一次）：</b>\n\n"
        "1️⃣ 在 Google Cloud（免费）创建项目：\n"
        "https://console.cloud.google.com/projectcreate\n"
        "可任意命名，例如 <code>armani-bot</code>。\n\n"
        "2️⃣ 启用 Drive API（点击 <b>启用</b>）：\n"
        "https://console.cloud.google.com/apis/library/drive.googleapis.com\n\n"
        "3️⃣ 创建服务账户和密钥：\n"
        "https://console.cloud.google.com/iam-admin/serviceaccounts\n"
        "→ <b>+ 创建服务账户</b> → 名称 <code>armani</code> → 完成\n"
        "→ 打开它 → <b>密钥</b> → <b>添加密钥</b> → <b>JSON</b> → 下载 <code>.json</code> 文件。\n\n"
        "📎 <b>以文档形式发送这个 JSON 文件</b>（回形针 → 文件）——后续我会一步步指导你。",
    ),
    "service.value_empty": ("Пришли значение текстом или /cancel", "Send the value as text or use /cancel", "请以文字发送该值，或使用 /cancel"),
    "service.email_invalid": (
        "Это не похоже на email. Пришли адрес вида <code>ivan@gmail.com</code>, или /cancel.",
        "That doesn’t look like an email address. Send an address such as <code>ivan@gmail.com</code>, or use /cancel.",
        "这看起来不像电子邮件地址。请发送类似 <code>ivan@gmail.com</code> 的地址，或使用 /cancel。",
    ),
    "service.gmail.email_saved": (
        "Адрес записал: <b>{email}</b>\n\n"
        "Теперь пришли <b>App Password</b> — те самые 16 символов со страницы Google.\n"
        "• Можно с пробелами — сам их уберу\n"
        "• Если вставилось 32 символа — похоже, вставилось дважды: проверю обе половины входом\n\n"
        "/cancel — отмена",
        "I saved the address: <b>{email}</b>\n\n"
        "Now send the <b>App Password</b> — the 16 characters from the Google page.\n"
        "• Spaces are fine — I’ll remove them\n"
        "• If 32 characters were pasted, it was probably pasted twice; I’ll check both halves by signing in\n\n"
        "/cancel — cancel",
        "已保存地址：<b>{email}</b>\n\n"
        "现在请发送 Google 页面上的 <b>应用专用密码</b>——16 个字符。\n"
        "• 可以包含空格，我会自行删除\n"
        "• 如果粘贴了 32 个字符，很可能重复粘贴了；我会通过登录检查两半\n\n"
        "/cancel — 取消",
    ),
    "service.gmail.first_email": (
        "Сначала пришли Gmail-адрес (например <code>ivan@gmail.com</code>).",
        "First send your Gmail address (for example <code>ivan@gmail.com</code>).",
        "请先发送 Gmail 地址（例如 <code>ivan@gmail.com</code>）。",
    ),
    "service.gmail.invalid_password": (
        "✕ Не похоже на App Password. Google показывает ровно <b>16 символов</b> "
        "четырьмя группами (например <code>abcd efgh ijkl mnop</code>).\n"
        "Открой страницу Паролей приложений заново и скопируй пароль целиком. Или /cancel.",
        "✕ That doesn’t look like an App Password. Google shows exactly <b>16 characters</b> "
        "in four groups (for example <code>abcd efgh ijkl mnop</code>).\n"
        "Reopen App passwords and copy the entire password. Or use /cancel.",
        "✕ 这看起来不像应用专用密码。Google 显示的是正好 <b>16 个字符</b>，分四组（例如 <code>abcd efgh ijkl mnop</code>）。\n"
        "请重新打开“应用专用密码”页面并完整复制密码，或使用 /cancel。",
    ),
    "service.gmail.check": (
        "✕ {error}\n\nПроверь: 2FA включена? Пароль скопирован целиком (16 символов)? "
        "Попробуй ещё раз или /cancel.",
        "✕ {error}\n\nCheck: is 2FA enabled? Did you copy the full 16-character password? "
        "Try again or use /cancel.",
        "✕ {error}\n\n请检查：是否已启用两步验证？是否完整复制了 16 个字符的密码？请重试或使用 /cancel。",
    ),
    "service.gmail.connected": (
        "✓ 📧 Gmail привязан: <b>{email}</b>{note}\n"
        "Агент теперь умеет: читать последние письма, искать по ящику, отправлять письма.",
        "✓ 📧 Gmail connected: <b>{email}</b>{note}\n"
        "The agent can now: read recent emails, search your inbox, and send emails.",
        "✓ 📧 Gmail 已连接：<b>{email}</b>{note}\n"
        "代理现在可以：读取最近的邮件、搜索收件箱和发送邮件。",
    ),
    "service.gmail.note32": (
        "\n(в твоём сообщении было 32 символа — взял рабочую половину, вход проверен)",
        "\n(your message contained 32 characters — I used the working half and verified sign-in)",
        "\n（你的消息包含 32 个字符——我使用了有效的一半，并已验证登录）",
    ),
    "service.gmail.error_2fa": (
        "Gmail отклонил вход: двухэтапная аутентификация не включена или это не App Password.",
        "Gmail rejected sign-in: two-step verification is disabled or this is not an App Password.",
        "Gmail 拒绝登录：未启用两步验证，或这不是应用专用密码。",
    ),
    "service.gmail.error_credentials": (
        "Gmail отклонил вход: адрес или пароль неверны.",
        "Gmail rejected sign-in: the address or password is incorrect.",
        "Gmail 拒绝登录：地址或密码错误。",
    ),
    "service.gmail.error_login": ("Gmail отклонил вход ({error}).", "Gmail rejected sign-in ({error}).", "Gmail 拒绝登录（{error}）。"),
    "service.gmail.error_connection": (
        "Не удалось связаться с Gmail ({error}). Попробуй ещё раз.",
        "Could not connect to Gmail ({error}). Try again.",
        "无法连接到 Gmail（{error}）。请重试。",
    ),
    "service.github.connected": (
        "✓ 🐙 GitHub привязан (аккаунт <b>{who}</b>).\n"
        "Агент теперь умеет: читать/создавать репо, класть файлы, коммитить.",
        "✓ 🐙 GitHub connected (account <b>{who}</b>).\n"
        "The agent can now: read/create repositories, save files, and commit changes.",
        "✓ 🐙 GitHub 已连接（账户 <b>{who}</b>）。\n"
        "代理现在可以：读取/创建仓库、保存文件和提交更改。",
    ),
    "service.github.error": ("GitHub не ответил ({error}). Попробуй ещё раз или /cancel.", "GitHub did not respond ({error}). Try again or use /cancel.", "GitHub 无响应（{error}）。请重试或使用 /cancel。"),
    "service.github.invalid_token": (
        "✕ Токен не работает (HTTP {status}). Открой ссылку из инструкции заново, "
        "создай новый токен и пришли его. Или /cancel.",
        "✕ The token does not work (HTTP {status}). Reopen the instruction link, "
        "create a new token, and send it. Or use /cancel.",
        "✕ 令牌无效（HTTP {status}）。请重新打开指令链接，创建新令牌并发送。或使用 /cancel。",
    ),
    "service.drive.context_lost": (
        "Контекст потерялся — начни заново: /services → Google Drive.",
        "The context was lost — start again: /services → Google Drive.",
        "上下文已丢失——请重新开始：/services → Google Drive。",
    ),
    "service.drive.checking": ("⏳ Проверяю доступ к папке…", "⏳ Checking folder access…", "⏳ 正在检查文件夹访问权限……"),
    "service.drive.folder_found": ("✓ Папка найдена.", "✓ Folder found.", "✓ 已找到文件夹。"),
    "service.drive.connected": (
        "✓ 📁 Google Drive привязан (папка <b>{folder}…</b>).\n"
        "Агент теперь умеет: класть файлы в папку (со ссылками), показывать содержимое, читать файлы.",
        "✓ 📁 Google Drive connected (folder <b>{folder}…</b>).\n"
        "The agent can now: save files to the folder (with links), show its contents, and read files.",
        "✓ 📁 Google Drive 已连接（文件夹 <b>{folder}…</b>）。\n"
        "代理现在可以：将文件（含链接）保存到文件夹、显示内容和读取文件。",
    ),
    "service.drive.verify_json": (
        "Это не JSON-ключ Google. Скачай файл с вкладки «Ключи» сервисного аккаунта.",
        "This is not a Google JSON key. Download the file from the service account’s “Keys” tab.",
        "这不是 Google JSON 密钥。请从服务账户的“密钥”标签页下载文件。",
    ),
    "service.drive.verify_fields": (
        "В файле нет client_email/private_key — это не ключ сервисного аккаунта. Скачай JSON с вкладки «Ключи».",
        "The file has no client_email/private_key — it is not a service-account key. Download the JSON from the “Keys” tab.",
        "文件中没有 client_email/private_key——这不是服务账户密钥。请从“密钥”标签页下载 JSON。",
    ),
    "service.drive.verify_activation": (
        "Ключ не активировался ({error}). Проверь, что Drive API включён.",
        "The key could not be activated ({error}). Check that the Drive API is enabled.",
        "密钥无法激活（{error}）。请检查是否已启用 Drive API。",
    ),
    "service.drive.verify_folder": (
        "Не вижу папку: поделись ею с сервисным аккаунтом (Редактор) и пришли ссылку ещё раз. Проверь адрес: {email}",
        "I cannot see the folder: share it with the service account (Editor) and send the link again. Check the address: {email}",
        "无法看到文件夹：请与服务账户共享（编辑者），然后重新发送链接。请检查地址：{email}",
    ),
    "service.drive.file_large": (
        "Файл слишком большой — нужен именно ключ JSON (пару КБ).",
        "The file is too large — I need the JSON key itself (a few KB).",
        "文件过大——需要 JSON 密钥本身（几 KB）。",
    ),
    "service.drive.send_json": (
        "Пришли JSON-ключ документом (скрепка → Файл) или вставь его текст. /cancel — отмена.",
        "Send the JSON key as a document (paperclip → File) or paste its text. /cancel — cancel.",
        "请以文档形式发送 JSON 密钥（回形针 → 文件），或粘贴其文本。 /cancel——取消。",
    ),
    "service.drive.invalid_json": (
        "Это не JSON-ключ. Скачай файл с вкладки «Ключи → Добавить ключ → JSON» и пришли документом.",
        "This is not a JSON key. Download the file from “Keys → Add key → JSON” and send it as a document.",
        "这不是 JSON 密钥。请从“密钥→添加密钥→JSON”下载文件并以文档形式发送。",
    ),
    "service.drive.missing_fields": (
        "В файле нет client_email/private_key — это не ключ сервисного аккаунта.",
        "The file has no client_email/private_key — it is not a service-account key.",
        "文件中没有 client_email/private_key——这不是服务账户密钥。",
    ),
    "service.drive.key_accepted": (
        "✓ Ключ принят, аккаунт: <code>{email}</code>\n\n"
        "<b>Последний шаг — папка:</b>\n"
        "1. Открой Google Drive → создай папку (например <code>ARMANI</code>)\n"
        "2. Правой кнопкой по папке → <b>Настроить доступ</b>\n"
        "3. Добавь <code>{email}</code> как <b>Редактор</b>\n"
        "4. Пришли мне ссылку на папку (или просто скопируй её ID из адресной строки)",
        "✓ Key accepted, account: <code>{email}</code>\n\n"
        "<b>Last step — the folder:</b>\n"
        "1. Open Google Drive → create a folder (for example <code>ARMANI</code>)\n"
        "2. Right-click the folder → <b>Share</b>\n"
        "3. Add <code>{email}</code> as an <b>Editor</b>\n"
        "4. Send me the folder link (or copy its ID from the address bar)",
        "✓ 密钥已接受，账户：<code>{email}</code>\n\n"
        "<b>最后一步——文件夹：</b>\n"
        "1. 打开 Google Drive→创建文件夹（例如 <code>ARMANI</code>）\n"
        "2. 右键点击文件夹→<b>共享</b>\n"
        "3. 添加 <code>{email}</code> 作为<b>编辑者</b>\n"
        "4. 将文件夹链接发给我（或直接从地址栏复制其 ID）",
    ),
})


_TRANSLATIONS.update({
    "oauth.not_configured_title": ("Не настроено", "Not configured", "尚未配置"),
    "oauth.not_configured": ("OAuth Google ещё не подключён к боту.", "Google OAuth is not connected to the bot yet.", "机器人尚未连接 Google OAuth。"),
    "oauth.invalid_title": ("Ошибка", "Error", "错误"),
    "oauth.invalid": ("Неверная ссылка.", "This link is invalid.", "链接无效。"),
    "oauth.denied_title": ("Доступ заблокирован Google", "Google access was blocked", "Google 拒绝了访问"),
    "oauth.denied": (
        "Приложение в режиме «Testing», а твой аккаунт не в списке тестировщиков.<br><br>"
        "Исправь за 1 минуту: Google Cloud Console → «Экран согласия OAuth» → "
        "кнопка <b>PUBLISH APP</b>.<br><br>Затем вернись в бот и нажми «Войти через Google» ещё раз.",
        "The app is in Testing mode and your account is not in the tester list.<br><br>"
        "Fix it in about 1 minute: Google Cloud Console → “OAuth consent screen” → "
        "<b>PUBLISH APP</b>.<br><br>Then return to the bot and tap “Sign in with Google” again.",
        "应用处于“Testing”模式，你的账户不在测试人员列表中。<br><br>"
        "大约 1 分钟内修复：Google Cloud Console→“OAuth 同意屏幕”→<b>PUBLISH APP</b>。\n<br>"
        "随后返回机器人并再次点击“使用 Google 登录”。",
    ),
    "oauth.cancelled_title": ("Отменено", "Cancelled", "已取消"),
    "oauth.cancelled": ("Ты отклонил доступ. Привязка не выполнена.", "You denied access. The account was not connected.", "你拒绝了访问请求。账户未连接。"),
    "oauth.expired_title": ("Ссылка устарела", "This link has expired", "链接已过期"),
    "oauth.expired": ("Открой привязку заново через /services в боте.", "Open the connection again through /services in the bot.", "请在机器人中通过 /services 重新连接。"),
    "oauth.failed_title": ("Не удалось", "Connection failed", "连接失败"),
    "oauth.failed": (
        "Google не вернул ключ сессии. Повтори привязку и подтверди доступ заново.",
        "Google did not return a session key. Repeat the connection and approve access again.",
        "Google 未返回会话密钥。请重新连接并再次确认访问权限。",
    ),
    "oauth.connected_title": ("✓ Google Drive привязан", "✓ Google Drive connected", "✓ Google Drive 已连接"),
    "oauth.connected": (
        "Возвращайся в бот — агент уже умеет работать с твоим Диском. Эту вкладку можно закрыть.",
        "Return to the bot — the agent can now work with your Drive. You can close this tab.",
        "请返回机器人——代理现在可以使用你的 Drive。此标签页可以关闭。",
    ),
    "oauth.error": ("Попробуй ещё раз через /services.", "Try again through /services.", "请通过 /services 重试。"),
    "site.invalid_or_missing": (
        "Ссылка недействительна или сайт ещё не создан.<br>Попроси агента: «сделай сайт».",
        "This link is invalid or the site has not been created yet.<br>Ask the agent: “make a site”.",
        "链接无效或网站尚未创建。<br>请请求代理：“制作网站”。",
    ),
    "site.no_index": (
        "У агента пока нет index.html.<br>Попроси: «опубликуй сайт».",
        "The agent does not have index.html yet.<br>Ask: “publish the site”.",
        "代理尚未创建 index.html。<br>请请求：“发布网站”。",
    ),
    "site.invalid": ("Ссылка недействительна.", "This link is invalid.", "链接无效。"),
    "site.file_not_found": ("Файл не найден.", "File not found.", "未找到文件。"),
})


_TRANSLATIONS.update({
    "quota.pool_title": ("🔗 <b>Фиксированные маршруты</b> (без fallback)", "🔗 <b>Fixed AI routes</b> (no fallback)", "🔗 <b>固定 AI 路由</b>（无备选）"),
    "quota.archive_title": ("Архив провайдеров (не используется)", "Archived providers (inactive)", "已归档的提供商（未使用）"),
    "quota.priority": (
        "Каждый уровень использует ровно один маршрут. При сбое бот сообщит об ошибке, не переключая модель или провайдера.",
        "Each tier uses exactly one route. On failure the bot reports an error without switching model or provider.",
        "每个级别只使用一个固定路由。失败时机器人会报告错误，不会切换模型或提供商。",
    ),
    "quota.tiers_title": ("📊 <b>Лимиты по уровням</b>", "📊 <b>Limits by tier</b>", "📊 <b>各级别限额</b>"),
    "quota.current": ("— сейчас отвечает: <b>{active}</b>", "— currently answered by: <b>{active}</b>", "——当前由 <b>{active}</b> 回答"),
    "quota.pause": (" ⏳пауза", " ⏳ paused", " ⏳ 已暂停"),
    "quota.keys_title": ("🔑 <b>Расход токенов по ключам и моделям</b>", "🔑 <b>Token usage by key and model</b>", "🔑 <b>各密钥和模型的 Token 用量</b>"),
    "quota.key": ("· ключ <code>{masked}</code>", "· key <code>{masked}</code>", "· 密钥 <code>{masked}</code>"),
    "quota.agent_tier": ("🤖 Агент", "🤖 Agent", "🤖 代理"),
    "quota.model_usage": (
        "токены usage: <b>{tokens}</b> · запросов: {requests} · без usage: {missing}",
        "usage tokens: <b>{tokens}</b> · requests: {requests} · without usage: {missing}",
        "usage Token：<b>{tokens}</b> · 请求：{requests} · 无 usage：{missing}",
    ),
    "quota.no_usage": (
        "usage не вернулся для записанных запросов (запросов: {requests})",
        "API returned no usage for recorded requests (requests: {requests})",
        "API 未返回这些记录的 usage（请求：{requests}）",
    ),
    "quota.no_records": (
        "Нет записей, связанных с текущим ключом; исторические данные неизвестны",
        "No records are linked to the current key; historical data is unknown",
        "没有与当前密钥关联的记录；历史数据未知",
    ),
    "quota.history_unknown": (
        "Учёт по ключам и моделям начат в этой версии; значения до его запуска неизвестны. Показаны только новые записи.",
        "Usage accounting by key and model starts with this version; earlier values are unknown. Only new records are shown.",
        "各密钥和模型的用量统计从本版本开始；此前的数值未知，仅显示新记录。",
    ),
    "quota.key_total": (
        "Итого по полученному usage: токены <b>{tokens}</b> · запросов: {requests}",
        "Total reported usage: <b>{tokens}</b> tokens · requests: {requests}",
        "累计已上报 usage：<b>{tokens}</b> Token · 请求：{requests}",
    ),
    "quota.usage_unavailable": (
        "Не удалось прочитать локальный учёт usage.",
        "Could not read the local usage ledger.",
        "无法读取本地 usage 账本。",
    ),
    "quota.groq_requests": (
        "осталось запросов: {remaining} из {limit} (сброс {reset})",
        "Requests remaining: {remaining} of {limit} (resets {reset})",
        "剩余请求数：{remaining}/{limit}（{reset} 重置）",
    ),
    "quota.groq_tokens": (
        "токенов окна: {remaining}/{limit} (сброс {reset})",
        "Window tokens: {remaining}/{limit} (resets {reset})",
        "窗口令牌：{remaining}/{limit}（{reset} 重置）",
    ),
    "quota.data_age": ("· данные {minutes} мин назад", "· data {minutes}m old", "· 数据于 {minutes} 分钟前"),
    "quota.data_now": ("· данные только что", "· data just now", "· 数据刚刚更新"),
    "quota.limit_unknown": ("см. тариф Google", "see Google's plan", "见 Google 套餐"),
    "quota.limit_flash_lite": ("15 зап/мин · 1500 зап/сутки", "15 requests/min · 1500 requests/day", "15 次请求/分钟 · 1500 次请求/天"),
    "quota.limit_flash": ("10 зап/мин · 250 зап/сутки", "10 requests/min · 250 requests/day", "10 次请求/分钟 · 250 次请求/天"),
    "quota.limit_pro": (
        "5 зап/мин · 100 зап/сутки (на твоём ключе квота почти нулевая — бонус-слот)",
        "5 requests/min · 100 requests/day (your key's quota is nearly zero — bonus slot)",
        "5 次请求/分钟 · 100 次请求/天（你的密钥配额几乎为零——额外名额）",
    ),
    "quota.usage_gemini": (
        "наш расход: {min} зап/мин · {day} зап/сутки (тариф: {limit})",
        "Our usage: {min} requests/min · {day} requests/day (plan: {limit})",
        "我们的用量：{min} 次请求/分钟 · {day} 次请求/天（套餐：{limit}）",
    ),
    "quota.token_pack": (
        "пак токенов: ~{left} осталось ({pct}% израсходовано)",
        "Token pack: ~{left} left ({pct}% used)",
        "令牌包：约 {left} 个剩余（已用 {pct}%）",
    ),
    "quota.pack_unknown": ("остаток пакa: /tokens", "Remaining pack balance: /tokens", "剩余令牌数：/tokens"),
    "quota.usage": (
        "наш расход: {min} зап/мин · {day} зап/сутки",
        "Our usage: {min} requests/min · {day} requests/day",
        "我们的用量：{min} 次请求/分钟 · {day} 次请求/天",
    ),
    "quota.ok_day": ("успешных за сутки: {count}", "successful today: {count}", "今日成功：{count}"),
    "quota.failures": ("сбоев: {count}", "failures: {count}", "失败：{count}"),
    "quota.last_failure": (", последний сбой: «{error}»", ", last error: “{error}”", "，最后一次错误：“{error}”"),
    "quota.cooldown": ("⏳ на паузе после сбоя", "⏳ paused after a failure", "⏳ 因故障暂停"),
    "quota.footer": (
        "Токены — usage.total_tokens из ответов API. Списание с баланса провайдера может отличаться из-за множителей модели; точный остаток баланса смотрите в личном кабинете.",
        "Tokens are usage.total_tokens from API responses. Provider balance deductions may differ because of model multipliers; check your exact balance in the provider cabinet.",
        "Token 为 API 响应中的 usage.total_tokens。由于模型倍率，实际余额扣款可能不同；请在服务商个人中心查看精确余额。",
    ),
})


_TRANSLATIONS.update({
    "agent.github_prompt": (
        "🤖 <b>Агент готов к работе</b>\n\n"
        "GitHub не привязан. Он нужен только для репозиториев, файлов и коммитов.\n\n"
        "Можно просто написать задачу — агент выполнит её без GitHub, и подсказка не будет повторяться во время этого сеанса. "
        "Если GitHub нужен, нажми кнопку ниже. При следующем выборе «Агента» предложение появится снова.",
        "🤖 <b>Agent is ready</b>\n\n"
        "GitHub is not linked. It is only needed for repositories, files and commits.\n\n"
        "You can simply send a task — the Agent will do it without GitHub, and this hint will not repeat during this session. "
        "If you need GitHub, tap the button below. The offer appears again the next time you select Agent.",
        "🤖 <b>智能体已就绪</b>\n\n"
        "GitHub 尚未连接，仅用于仓库、文件和提交。\n\n"
        "你可以直接发送任务——智能体无需 GitHub 也能完成，本次会话不会重复此提示。\n"
        "如需使用 GitHub，请点击下方按钮。下次选择“智能体”时会再次显示。",
    ),
    "agent.github_link": (
        "🐙 Привязать GitHub", "🐙 Link GitHub", "🐙 连接 GitHub",
    ),
    "agent.github_continue": (
        "👉 Продолжить без GitHub", "👉 Continue without GitHub", "👉 不使用 GitHub 继续",
    ),
    "agent.github_ready": (
        "✓ Поля токена закрыты. GitHub привязан, режим «Агент» снова активен — можно написать задачу.",
        "✓ Token fields are closed. GitHub is linked and Agent is active again — you can send a task.",
        "✓ 令牌输入框已关闭。GitHub 已连接，智能体已恢复——现在可以发送任务。",
    ),
    "agent.github_already_linked": (
        "GitHub уже привязан.", "GitHub is already linked.", "GitHub 已连接。",
    ),
    "agent.github_cancelled": (
        "Привязка отменена. Режим «Агент» снова активен; GitHub можно не привязывать.",
        "Linking cancelled. Agent is active again; you can continue without GitHub.",
        "已取消连接。智能体已恢复，可以不使用 GitHub 继续。",
    ),
    "service.github_open": (
        "🐙 Открыть GitHub для токена", "🐙 Open GitHub to create a token", "🐙 打开 GitHub 创建令牌",
    ),
    "command.help": (
        "Как пользоваться", "How to use", "如何使用",
    ),
    "guide.text": (
        "📖 <b>Как пользоваться ARMANI AI</b>\n\n"
        "<b>1. Обычный чат</b>\n"
        "Нажми «💬 Чат» или просто напиши запрос — бот сам выберет текст, код или картинку.\n"
        "• «Новый чат» — начать новый диалог.\n"
        "• Фото + описание изменения — правка изображения.\n"
        "• <code>/files</code> — файлы агента, <code>/export</code> — экспорт чата.\n\n"
        "<b>2. Агент</b>\n"
        "Выбери «🤖 Агент». Он сам планирует шаги, пишет код, ищет в интернете и ведёт заметки.\n"
        "GitHub нужен только для репозиториев, файлов и коммитов. Если он не привязан, появится кнопка «Привязать GitHub».\n"
        "Можно не нажимать её и просто написать задачу — агент работает без GitHub. Подсказка не повторяется во время этого сеанса; "
        "при следующем выборе «Агента» она появится снова.\n\n"
        "<b>3. Привязка GitHub</b>\n"
        "Нажми «Привязать GitHub» → открой ссылку на создание токена → выбери доступ <code>repo</code> → <b>Generate token</b> → "
        "отправь токен следующим сообщением. После проверки бот покажет аккаунт и вернёт режим агента. <code>/cancel</code> — отмена.\n\n"
        "<b>4. Мини-приложение</b>\n"
        "Открой его кнопкой из закреплённого сообщения ARMANI AI. Там чаты, память, файлы и сервисы. "
        "Ключи вводятся только в личном чате бота.\n\n"
        "<b>5. Команды</b>\n"
        "<code>/start</code> — меню; <code>/new</code> — новый чат; <code>/services</code> — сервисы; "
        "<code>/language</code> — язык; <code>/cancel</code> — отмена; <code>/help</code> — эта инструкция.",
        "📖 <b>How to use ARMANI AI</b>\n\n"
        "<b>1. Regular chat</b>\n"
        "Tap “💬 Chat” or simply write a request — the bot chooses text, code or an image itself.\n"
        "• “New chat” starts a new dialogue.\n"
        "• A photo plus an edit instruction edits the image.\n"
        "• <code>/files</code> — agent files; <code>/export</code> — export the chat.\n\n"
        "<b>2. Agent</b>\n"
        "Select “🤖 Agent”. It plans steps, writes code, searches the web and keeps notes.\n"
        "GitHub is only needed for repositories, files and commits. If it is not linked, a “Link GitHub” button appears.\n"
        "You can ignore it and simply send a task — Agent works without GitHub. The hint does not repeat during this session; "
        "it appears again the next time you select Agent.\n\n"
        "<b>3. Link GitHub</b>\n"
        "Tap “Link GitHub” → open the token-creation link → choose <code>repo</code> access → <b>Generate token</b> → "
        "send the token in your next message. After verification the bot shows the account and restores Agent. <code>/cancel</code> cancels.\n\n"
        "<b>4. Mini-app</b>\n"
        "Open it with the button in the pinned ARMANI AI message. Chats, memory, files and services are there. "
        "Keys are entered only in the bot’s private chat.\n\n"
        "<b>5. Commands</b>\n"
        "<code>/start</code> — menu; <code>/new</code> — new chat; <code>/services</code> — services; "
        "<code>/language</code> — language; <code>/cancel</code> — cancel; <code>/help</code> — this guide.",
        "📖 <b>如何使用 ARMANI AI</b>\n\n"
        "<b>1. 普通聊天</b>\n"
        "点击“💬 聊天”或直接发送请求——机器人会自动选择文本、代码或图片。\n"
        "• “新聊天”开始新的对话。\n"
        "• 照片加修改说明即可编辑图片。\n"
        "• <code>/files</code> 查看代理文件，<code>/export</code> 导出聊天。\n\n"
        "<b>2. 智能体</b>\n"
        "选择“🤖 智能体”。它会规划步骤、编写代码、搜索网络并记录笔记。\n"
        "GitHub 仅用于仓库、文件和提交。未连接时会显示“连接 GitHub”按钮。\n"
        "你可以忽略按钮并直接发送任务——智能体无需 GitHub 也能工作。本次会话不会重复提示；下次选择“智能体”时会再次显示。\n\n"
        "<b>3. 连接 GitHub</b>\n"
        "点击“连接 GitHub”→打开令牌创建链接→选择 <code>repo</code> 权限→<b>Generate token</b>→"
        "在下一条消息中发送令牌。验证后机器人会显示账户并恢复智能体。<code>/cancel</code> 可取消。\n\n"
        "<b>4. 小程序</b>\n"
        "通过置顶的 ARMANI AI 消息中的按钮打开。在这里聊天、记忆、文件和服务。密钥只在机器人私聊中输入。\n\n"
        "<b>5. 命令</b>\n"
        "<code>/start</code> 主菜单；<code>/new</code> 新聊天；<code>/services</code> 服务；"
        "<code>/language</code> 语言；<code>/cancel</code> 取消；<code>/help</code> 本指南。",
    ),
})


_TRANSLATIONS.update({
    "command.start": ("Запуск / главное меню", "Start / main menu", "启动 / 主菜单"),
    "command.new": ("Новый чат", "New chat", "新聊天"),
    "command.cancel": ("Отменить действие", "Cancel action", "取消操作"),
    "command.files": ("Файлы", "Files", "文件"),
    "command.export": ("Экспорт чата", "Export chat", "导出聊天"),
    "command.language": ("Язык", "Language", "语言"),
    "command.services": ("Сервисы", "Services", "服务"),
    "command.stats": ("Статистика", "Statistics", "统计"),
    "command.users": ("Список пользователей", "User list", "用户列表"),
    "command.tokens": ("Остаток токенов", "Token balance", "令牌余额"),
    "command.apis": ("Фиксированные маршруты", "Fixed AI routes", "固定 AI 路由"),
    "command.keys": ("Расход по ключам и моделям", "Usage by key and model", "各密钥和模型的用量"),
    "command.tiers": ("Лимиты по уровням", "Limits by tier", "各级别限额"),
    "command.sys": ("Системный статус", "System status", "系统状态"),
    "command.invite": ("Пригласить", "Invite", "邀请"),
})


_TRANSLATIONS.update({
    # Agent tool results and status messages. Dynamic paths, URLs, source text,
    # and raw provider diagnostics are passed through unchanged.
    "agent.file_missing": ("Файл {path} не существует", "File {path} does not exist", "文件 {path} 不存在"),
    "agent.directory_listing": ("Каталог {path}: {items}", "Directory {path}: {items}", "目录 {path}：{items}"),
    "agent.write_file": ("Записано {count} символов в {path}", "Wrote {count} characters to {path}", "已写入 {path}（{count} 个字符）"),
    "agent.empty_python_output": ("(пустой вывод)", "(no output)", "（无输出）"),
    "agent.python_timeout": ("Тайм-аут: код выполнялся дольше 60 секунд", "Timeout: code ran for more than 60 seconds", "超时：代码执行超过 60 秒"),
    "agent.web_fetch_failed": ("Не удалось прочитать {url}: {error}", "Could not read {url}: {error}", "无法读取 {url}：{error}"),
    "agent.web_search_failed": ("Поиск не удался: {error}", "Search failed: {error}", "搜索失败：{error}"),
    "agent.unsupported_operation": ("не поддерживается", "not supported", "不支持"),
    "agent.calc_error": ("Ошибка выражения: {error}", "Expression error: {error}", "表达式错误：{error}"),
    "agent.note_saved": ("Заметка сохранена", "Note saved", "笔记已保存"),
    "agent.notes_empty": ("Заметок нет", "No notes", "没有笔记"),
    "agent.deleted": ("Удалено", "Deleted", "已删除"),
    "agent.unknown_action": ("Неизвестное действие (add/list/delete)", "Unknown action (add/list/delete)", "未知操作（add/list/delete）"),
    "agent.github_unlinked": (
        "GitHub не привязан. Юзер должен привязать: /services -> GitHub -> вставить Personal Access Token (repo scope).",
        "GitHub is not linked. Link it via /services -> GitHub and paste a Personal Access Token (repo scope).",
        "尚未链接 GitHub。请通过 /services -> GitHub 链接，并粘贴 Personal Access Token（repo scope）。",
    ),
    "agent.github_stats": ("Логин: {login}, репозиториев: {count} публичных", "Login: {login}, repositories: {count} public", "登录：{login}，公共仓库：{count}"),
    "agent.github_repo_item": ("{name} ({visibility}, обновлён {date})", "{name} ({visibility}, updated {date})", "{name}（{visibility}，更新于 {date}）"),
    "agent.private": ("приват", "private", "私有"),
    "agent.public": ("публич", "public", "公开"),
    "agent.repos_empty": ("Репозиториев нет", "No repositories", "没有仓库"),
    "agent.github_written": ("Записано в {repo}/{path} (HTTP {status})", "Written to {repo}/{path} (HTTP {status})", "已写入 {repo}/{path}（HTTP {status}）"),
    "agent.repository": ("Репозиторий: {name}", "Repository: {name}", "仓库：{name}"),
    "agent.github_error": ("Ошибка GitHub: {error}", "GitHub error: {error}", "GitHub 错误：{error}"),
    "agent.unknown_action_generic": ("Неизвестное действие", "Unknown action", "未知操作"),
    "agent.gmail_unlinked": ("Gmail не привязан: /services -> Gmail -> App Password.", "Gmail is not linked: /services -> Gmail -> App Password.", "尚未链接 Gmail：/services -> Gmail -> App Password。"),
    "agent.gmail_email_missing": ("Не указан Gmail-адрес: /services -> Gmail -> пришли адрес (одной строкой после токена).", "No Gmail address is set: /services -> Gmail -> send the address on one line after the token.", "未设置 Gmail 地址：/services -> Gmail，在 token 后单独一行发送地址。"),
    "agent.gmail_from": ("— от {sender}", "— from {sender}", "— 来自 {sender}"),
    "agent.gmail_empty": ("Писем нет", "No emails", "没有邮件"),
    "agent.no_subject": ("(без темы)", "(no subject)", "（无主题）"),
    "agent.gmail_sent": ("Письмо отправлено на {to}", "Email sent to {to}", "邮件已发送至 {to}"),
    "agent.nothing_found": ("Ничего не найдено", "Nothing found", "未找到内容"),
    "agent.gmail_error": ("Ошибка Gmail: {error}", "Gmail error: {error}", "Gmail 错误：{error}"),
    "agent.gmail_actions": ("Действия: read (limit=), send (to=, subject=, body=), search (query=)", "Actions: read (limit=), send (to=, subject=, body=), search (query=)", "操作：read (limit=)、send (to=, subject=, body=)、search (query=)"),
    "agent.price_site_unavailable": ("[{label}] site:поиск временно недоступен (капча/лимит)", "[{label}] site search temporarily unavailable (captcha/limit)", "[{label}] 站点搜索暂时不可用（验证码/限制）"),
    "agent.price_direct_links": ("[{label}] прямые ссылки на товары:\n{links}", "[{label}] direct product links:\n{links}", "[{label}] 商品直连：\n{links}"),
    "agent.price_no_links": ("[{label}] site:поиск прошёл, товарных ссылок не нашёл", "[{label}] site search completed, no product links found", "[{label}] 站点搜索已完成，未找到商品链接"),
    "agent.price_card_failed": ("[{label} · карточка] не отрисовалась: {url}", "[{label} · card] could not be rendered: {url}", "[{label} · 卡片]无法渲染：{url}"),
    "agent.price_prices": ("[{label} · карточка] {name} → цены: {prices} ({url})", "[{label} · card] {name} → prices: {prices} ({url})", "[{label} · 卡片] {name} → 价格：{prices}（{url}）"),
    "agent.price_no_price": ("[{label} · карточка] {name} → цена не отобразилась (страница отрисовалась частично)", "[{label} · card] {name} → price was not displayed (page was partially rendered)", "[{label} · 卡片] {name} → 未显示价格（页面仅部分渲染）"),
    "agent.price_aggregators": ("[Агрегаторы/обзоры]\n{items}", "[Aggregators/reviews]\n{items}", "[价格聚合/评测]\n{items}"),
    "agent.price_all_unavailable": ("Все каналы цен временно недоступны. Сообщи пользователю честно: рыночные витрины блокируют серверные IP.", "All price channels are temporarily unavailable. Tell the user honestly: marketplace storefronts block server IPs.", "所有价格渠道暂时不可用。请诚实告知用户：电商店铺屏蔽了服务器 IP。"),
    "agent.marketplace_yandex": ("Яндекс Маркет", "Yandex Market", "Yandex Market"),
    "agent.drive_unlinked": ("Google Drive не привязан: /services -> Google Drive -> «Войти через Google» (один клик).", "Google Drive is not linked: /services -> Google Drive -> “Sign in with Google” (one click).", "尚未链接 Google Drive：/services -> Google Drive -> “使用 Google 登录”（一次点击）。"),
    "agent.drive_key_invalid": ("Ключ Drive не работает ({error}). Перепривяжи: /services.", "The Drive key does not work ({error}). Relink it: /services.", "Drive 密钥不可用（{error}）。请重新链接：/services。"),
    "agent.drive_oauth_failed": ("OAuth Google не обновился (HTTP {status}). Перепривяжи: /services.", "Google OAuth could not be refreshed (HTTP {status}). Relink it: /services.", "Google OAuth 刷新失败（HTTP {status}）。请重新链接：/services。"),
    "agent.drive_empty_folder": ("Папка пуста.", "The folder is empty.", "文件夹为空。"),
    "agent.drive_list_http": ("Drive list: HTTP {status} ({error})", "Drive list: HTTP {status} ({error})", "Drive 列表：HTTP {status}（{error}）"),
    "agent.drive_upload_http": ("Drive upload: HTTP {status} ({error})", "Drive upload: HTTP {status} ({error})", "Drive 上传：HTTP {status}（{error}）"),
    "agent.drive_read_http": ("Drive read: HTTP {status} ({error})", "Drive read: HTTP {status} ({error})", "Drive 读取：HTTP {status}（{error}）"),
    "agent.drive_uploaded": ("Загружено: {name} → {url}", "Uploaded: {name} → {url}", "已上传：{name} → {url}"),
    "agent.drive_file_not_found": ("Файл не найден. Используй action=list чтобы увидеть id.", "File not found. Use action=list to see IDs.", "未找到文件。请使用 action=list 查看 ID。"),
    "agent.drive_content": ("Содержимое (первые {count} символов):\n{text}", "Content (first {count} characters):\n{text}", "内容（前 {count} 个字符）：\n{text}"),
    "agent.drive_error": ("Ошибка Drive: {error}", "Drive error: {error}", "Drive 错误：{error}"),
    "agent.drive_actions": ("Действия: list, upload (name=, content=), read (name= или file_id=)", "Actions: list, upload (name=, content=), read (name= or file_id=)", "操作：list、upload (name=, content=)、read (name= 或 file_id=)"),
    "agent.path_outside": ("путь вне рабочей папки", "path outside the working folder", "路径超出工作目录"),
    "agent.forbidden_path": ("Запрещённый путь: {error}", "Forbidden path: {error}", "禁止的路径：{error}"),
    "agent.file_saved": ("Сохранено: {path} ({count} символов)", "Saved: {path} ({count} characters)", "已保存：{path}（{count} 个字符）"),
    "agent.append_missing": ("Файла нет — сначала save: {path}", "File does not exist — run save first: {path}", "文件不存在——请先执行 save：{path}"),
    "agent.appended": ("Дописано: {path} (+{count} символов, всего {total})", "Appended: {path} (+{count} characters, total {total})", "已追加：{path}（+{count} 个字符，总计 {total}）"),
    "agent.workspace_empty": ("Рабочая папка пуста.", "The working folder is empty.", "工作目录为空。"),
    "agent.file_missing_generic": ("Файла нет: {path}. Сначала action=list.", "File does not exist: {path}. Run action=list first.", "文件不存在：{path}。请先执行 action=list。"),
    "agent.file_missing_short": ("Файла нет: {path}", "File does not exist: {path}", "文件不存在：{path}"),
    "agent.file_deleted": ("Удалено: {path}", "Deleted: {path}", "已删除：{path}"),
    "agent.files_error": ("Ошибка files: {error}", "Files error: {error}", "files 错误：{error}"),
    "agent.files_actions": ("Действия: save (path=, content=), append (path=, content=), list, read (path=), delete (path=)", "Actions: save (path=, content=), append (path=, content=), list, read (path=), delete (path=)", "操作：save (path=, content=)、append (path=, content=)、list、read (path=)、delete (path=)"),
    "agent.deep_limit": ("ЛИМИТ: deep_research уже вызывался дважды. Синтезируй финальный ответ из полученных заметок прямо сейчас.", "LIMIT: deep_research has already been called twice. Synthesize the final answer from the notes now.", "已达限制：deep_research 已调用两次。请立即根据现有笔记总结最终回复。"),
    "agent.query_required": ("Нужен query.", "A query is required.", "需要 query。"),
    "agent.deep_failed": ("deep_research не удался ({error}): попробуй web_search или позже.", "deep_research failed ({error}): try web_search or try later.", "deep_research 失败（{error}）：请尝试 web_search 或稍后重试。"),
    "agent.docs_empty": ("Документов нет — пользователь может прислать PDF/DOCX/TXT в чат.", "No documents — the user can send PDF/DOCX/TXT in chat.", "没有文档——用户可以在本聊天中发送 PDF/DOCX/TXT。"),
    "agent.doc_not_found": ("Документ не найден. action=list покажет доступные.", "Document not found. action=list will show available documents.", "未找到文档。action=list 可查看可用文档。"),
    "agent.prompt_required": ("Нужен prompt.", "A prompt is required.", "需要 prompt。"),
    "agent.image_ready": ("Картинка готова ({model}): {path} ({size} {unit}). Юзер заберёт через /files.", "Image ready ({model}): {path} ({size} {unit}). The user can retrieve it via /files.", "图像已生成（{model}）：{path}（{size} {unit}）。用户可通过 /files 获取。"),
    "agent.draw_error": ("Ошибка draw_image: {error}", "draw_image error: {error}", "draw_image 错误：{error}"),
    "agent.salvage": (
        "Ты выдал код текстом — так нельзя. Примени его САМ через files: save/append частями по ~1200 символов в нужные файлы (если что-то уже применено — только недостающее). Затем верни короткое подтверждение и список файлов. БЕЗ кода в ответе и без инструкций пользователю.",
        "You returned code as text — that is not allowed. Apply it YOURSELF through files: save/append in chunks of about 1200 characters to the required files (if part is already applied, only the missing part). Then return a short confirmation and the file list. NO code in the answer and no instructions to the user.",
        "你以文本形式给出了代码——这不可行。请自行通过 files 应用：按约 1200 个字符分块 save/append 到需要的文件（若已有部分已应用，只补充缺失部分）。随后简短确认并列出文件。回答中不要包含代码或给用户操作说明。",
    ),
    "agent.final_text_request": ("Дай финальный текстовый ответ без вызова инструментов: что сделано и результат.", "Give a final text answer without calling tools: what was done and the result.", "请给出最终文本回复，不要调用工具：说明已完成什么及结果。"),
    "agent.tool_timeout": ("(время задачи истекло — инструмент не выполнен)", "(task time expired — tool was not executed)", "（任务时间已到——工具未执行）"),
    "agent.time_up": ("Время задачи истекает — БОЛЬШЕ вызовов инструментов не делай. Дай финальный ответ из того, что уже выяснил (цитаты + источники, если есть).", "Task time is expiring — DO NOT make more tool calls. Give a final answer from what you have learned (quotes + sources, if available).", "任务时间即将到期——不要再调用工具。根据已获得的信息给出最终回复（引用和来源，如有）。"),
    "agent.unknown_tool": ("Неизвестный инструмент", "Unknown tool", "未知工具"),
    "agent.tool_error": ("Ошибка инструмента: {error}", "Tool error: {error}", "工具错误：{error}"),
    "agent.no_response": ("3 попытки без ответа", "3 attempts with no response", "3 次尝试无响应"),
    "agent.forced_final": ("Шаги/время исчерпаны. Сформируй финальный ответ из того, что уже выяснил: что сделал, какие результаты получил, какие источники недоступны и почему. Без вызовов инструментов.", "Steps/time are exhausted. Form the final answer from what you have learned: what you did, what results you got, which sources are unavailable and why. Do not call tools.", "步骤/时间已用尽。请根据已获得的信息形成最终回复：说明做了什么、获得了什么结果、哪些来源不可用及原因。不要调用工具。"),
    "agent.digest_prompt": ("Задача: {prompt}\n\nРезультаты выполненных шагов:\n{facts}\n\n{forced}", "Task: {prompt}\n\nResults of completed steps:\n{facts}\n\n{forced}", "任务：{prompt}\n\n已执行步骤的结果：\n{facts}\n\n{forced}"),
    "agent.steps_exhausted": ("Не смог довести задачу до конца в отведённые шаги (источники данных сейчас жёстко лимитируют серверные запросы). Попробуй позже или разбей задачу.", "I could not complete the task within the allocated steps (data sources currently strictly limit server requests). Try later or split the task.", "在分配的步骤内无法完成任务（数据源目前严格限制服务器请求）。请稍后重试或拆分任务。"),
    "agent.memory_context": ("Что ты помнишь о пользователе (учитывай, но не цитируй целиком):\n{memory}", "What you remember about the user (consider it, but do not quote it in full):\n{memory}", "你记得的关于用户的信息（请考虑，但不要完整引用）：\n{memory}"),
})


_TRANSLATIONS.update({
    # Model-facing tool descriptions are localized as well; tool names and
    # parameter schemas remain technical identifiers and are unchanged.
    "agent.tool_desc.run_python": ("Запустить Python-код и получить вывод. Для вычислений, генерации файлов, проверки логики.", "Run Python code and get its output. For calculations, file generation, and logic checks.", "运行 Python 代码并获取输出。用于计算、生成文件和检查逻辑。"),
    "agent.tool_desc.web_search": ("Поиск в интернете. Возвращает список ссылок с описаниями.", "Search the internet. Returns a list of links with descriptions.", "搜索互联网。返回带描述的链接列表。"),
    "agent.tool_desc.web_fetch": ("Прочитать содержимое веб-страницы по URL.", "Read the contents of a web page by URL.", "通过 URL 读取网页内容。"),
    "agent.tool_desc.notes": ("Личные заметки и задачи: add (text=), list, delete (id=).", "Personal notes and tasks: add (text=), list, delete (id=).", "个人笔记和任务：add (text=)、list、delete (id=)。"),
    "agent.tool_desc.github": ("Работа с GitHub (если привязан): me, list_repos, read_file (repo=, path=), write_file (repo=, path=, content=), create_repo (name=).", "Work with GitHub (if linked): me, list_repos, read_file (repo=, path=), write_file (repo=, path=, content=), create_repo (name=).", "使用 GitHub（如果已链接）：me、list_repos、read_file (repo=, path=)、write_file (repo=, path=, content=)、create_repo (name=)。"),
    "agent.tool_desc.calculate": ("Точный калькулятор выражений.", "Exact expression calculator.", "精确的表达式计算器。"),
    "agent.tool_desc.gdrive": ("Google Drive пользователя (если привязан): list — файлы в папке, upload (name=, content=) — сохранить текстовый файл и получить ссылку, read (name= или file_id=) — прочитать текст файла.", "User's Google Drive (if linked): list — files in the folder, upload (name=, content=) — save a text file and get a link, read (name= or file_id=) — read a text file.", "用户的 Google Drive（如果已链接）：list — 文件夹中的文件，upload (name=, content=) — 保存文本文件并获取链接，read (name= 或 file_id=) — 读取文本文件。"),
    "agent.tool_desc.price_compare": ("Сверка цен на товар по маркетплейсам (Wildberries, Ozon, Яндекс Маркет): возвращает прямые ссылки на товары и фрагменты цен. Вызывай для задач типа «сверь цены на ВБ, Озон и Маркете».", "Compare product prices across marketplaces (Wildberries, Ozon, Yandex Market): returns direct product links and price fragments. Use for tasks such as comparing prices on WB, Ozon, and Yandex Market.", "比较电商平台上的商品价格（Wildberries、Ozon、Yandex Market）：返回商品直连和价格片段。用于比较 WB、Ozon 和 Yandex Market 价格等任务。"),
    "agent.tool_desc.files": ("Файловое рабочее пространство пользователя (персистентное): save (path=, content=) — создать/перезаписать файл проекта (html/css/py/json/...), list — все файлы, read (path=), delete (path=). Для сайтов/ботов создавай полноценную структуру файлов (index.html, style.css...), а не вываливай весь код в чат. Пользователь забирает файлы командой /files.", "User's persistent file workspace: save (path=, content=) — create/overwrite a project file (html/css/py/json/...), list — all files, read (path=), delete (path=). For sites/bots create a complete file structure (index.html, style.css...), rather than dumping all code in chat. The user retrieves files with /files.", "用户的持久化文件工作区：save (path=, content=) — 创建/覆盖项目文件（html/css/py/json/...），list — 所有文件，read (path=)、delete (path=)。为网站/机器人创建完整文件结构（index.html、style.css...），不要在聊天中堆积所有代码。用户可通过 /files 获取文件。"),
    "agent.tool_desc.deep_research": ("ГЛУБОКИЙ ПОИСК по типу Перплексити (используй ПЕРВЫМ для задач «найди/расскажи/что случилось/сравни по интернету»): сам ищет по 4 каналам (веб/википедия/новости), читает топ-источники целиком и возвращает выжимки с URL для цитирования в ответе [1]..[N].", "DEEP RESEARCH in the style of Perplexity (use FIRST for “find/tell what happened/compare on the internet” tasks): searches 4 channels (web/Wikipedia/news), reads top sources in full, and returns excerpts with URLs for citations [1]..[N].", "类似 Perplexity 的深度搜索（查找/说明发生了什么/网络比较类任务请首先使用）：搜索 4 个渠道（网络/维基百科/新闻），完整阅读顶部来源并返回带 URL 的摘录，供回答中引用 [1]..[N]。"),
    "agent.tool_desc.docs": ("Документы пользователя, загруженные им в чат (PDF/DOCX/TXT): list — список с id, read (doc_id= или name=) — текст документа. Используй для задач по файлам пользователя: договоры, отчёты, резюме, код.", "User documents uploaded to chat (PDF/DOCX/TXT): list — list with IDs, read (doc_id= or name=) — document text. Use for user file tasks: contracts, reports, resumes, code.", "用户在聊天中上传的文档（PDF/DOCX/TXT）：list — 带 ID 的列表，read (doc_id= 或 name=) — 文档文本。用于用户文件任务：合同、报告、简历、代码。"),
    "agent.tool_desc.draw_image": ("Сгенерировать картинку (логотип, иллюстрацию, фон) и сохранить в рабочую папку: prompt (что нарисовать) + name (имя файла.jpg).", "Generate an image (logo, illustration, background) and save it to the working folder: prompt (what to draw) + name (filename.jpg).", "生成图像（标志、插图、背景）并保存到工作目录：prompt（绘制内容）+ name（文件名.jpg）。"),
    "agent.tool_desc.gmail": ("Gmail пользователя (если привязан): read (limit=) — последние письма, send (to=, subject=, body=) — отправить, search (query=) — поиск.", "User's Gmail (if linked): read (limit=) — latest emails, send (to=, subject=, body=) — send, search (query=) — search.", "用户的 Gmail（如果已链接）：read (limit=) — 最新邮件，send (to=, subject=, body=) — 发送，search (query=) — 搜索。"),
})


_TRANSLATIONS.update({
    # Provider/agent pipeline messages. Raw API diagnostics and source content
    # are values, not translated interface prose.
    "provider.timeout": ("Тайм-аут запроса к нейросети ({error})", "Neural network request timed out ({error})", "神经网络请求超时（{error}）"),
    "provider.network": ("Сетевая ошибка ({error})", "Network error ({error})", "网络错误（{error}）"),
    "provider.bad_stream": ("кривой ответ модели: {error}", "Malformed model response: {error}", "模型返回了无效响应：{error}"),
    "provider.bad_response": ("кривой ответ модели (нет content): {error}", "Malformed model response (no content): {error}", "模型返回了无效响应（无 content）：{error}"),
    "provider.empty_response": ("модель вернула пустой ответ", "The model returned an empty response", "模型返回了空响应"),
    "provider.empty_marker": ("пустой ответ", "empty response", "空响应"),
    "provider.all_unavailable": ("Все провайдеры пула недоступны", "All providers in the pool are unavailable", "池中的所有提供商均不可用"),
    "provider.stream_interrupted": ("стрим оборвался на середине: {error}", "The stream was interrupted mid-response: {error}", "流式响应中途中断：{error}"),
    "provider.unexpected_response": ("Неожиданный ответ модели: {error}", "Unexpected model response: {error}", "模型返回了意外响应：{error}"),
    "provider.vision_no_image": ("модель не получила изображение (ответ-отписка)", "The model did not receive the image (refusal response)", "模型未收到图像（拒绝响应）"),
    "provider.task_failed": ("Задача {status}: {error}", "Task {status}: {error}", "任务 {status}：{error}"),
    "provider.generation_timeout": ("Превышено время ожидания генерации", "Generation wait timed out", "生成等待超时"),
    "provider.image_start_failed": ("Не удалось запустить задачу: {error}", "Could not start the task: {error}", "无法启动任务：{error}"),
    "provider.image_missing": ("Модель не вернула картинку", "The model did not return an image", "模型未返回图像"),
    "provider.generator_busy": ("Бесплатный генератор занят ({error}). Попробуй ещё раз через минуту.", "The free generator is busy ({error}). Try again in a minute.", "免费生成器正忙（{error}）。请一分钟后重试。"),
    "provider.director_unavailable": ("режиссёр: все провайдеры недоступны", "director: all providers are unavailable", "导演：所有提供商均不可用"),
    "provider.search_limited": ("Поисковики временно ограничили запросы — попробуй через минуту", "Search engines have temporarily limited requests — try again in a minute", "搜索引擎暂时限制了请求——请一分钟后重试"),
    "provider.no_sources": ("ИСТОЧНИКОВ НЕ НАЙДЕНО: поисковые каналы не ответили по этому запросу.", "NO SOURCES FOUND: the search channels did not respond to this query.", "未找到来源：搜索渠道没有响应此查询。"),
    "provider.unknown_error": ("неизвестная ошибка", "unknown error", "未知错误"),
    "provider.source": ("[ИСТОЧНИК {index}]", "[SOURCE {index}]", "[来源 {index}]"),
    "provider.content": ("Содержание", "Content", "内容"),
    "provider.fragment": ("Фрагмент", "Fragment", "片段"),
    "provider.page_no_text": ("(страница не отдала текст)", "(the page did not provide text)", "（页面未提供文本）"),
    "provider.wikipedia_suffix": ("— Википедия", "— Wikipedia", "— 维基百科"),
    "provider.answer_format": (
        "ФОРМАТ ОТВЕТА (обязательно): отвечай коротко и строго по этапам. "
        "Для задачи с несколькими шагами используй ровно «1. Задача», «2. Решение», «3. Результат»; "
        "не добавляй другие заголовки, декоративные разделители и повторы. "
        "Списки оформляй через «•», без вложенной хаотичной разметки. "
        "Для кода: краткое «1. Решение», блок кода, затем «2. Проверка» только если проверка реально выполнена. "
        "Для приветствия или одного факта достаточно одного короткого абзаца. Не выдумывай результаты. "
        "Перед ответом проверь орфографию, пунктуацию и смысл. Не используй случайные символы, обрывки, "
        "декоративный мусор, противоречия или бессмысленные фразы. Распределяй мысли по понятным абзацам "
        "или пунктам и объясняй непонятные термины без повторов.",
        "ANSWER FORMAT (required): answer concisely and in strict stages. "
        "For a multi-step task use exactly '1. Task', '2. Solution', '3. Result'; "
        "do not add other headings, decorative separators, or repeated summaries. "
        "Use '•' for lists without chaotic nesting. For code: a brief '1. Solution', "
        "a code block, then '2. Verification' only when verification was actually run. "
        "A greeting or one fact needs only one short paragraph. Never invent results. "
        "Before answering, check spelling, punctuation, and meaning. Never include stray characters, "
        "truncated fragments, decorative clutter, contradictions, or nonsensical phrases. "
        "Organize ideas into clear paragraphs or points and explain unfamiliar terms without repetition.",
        "回答格式（必须）：简洁、严格地按阶段回答。多步骤任务只能使用“1. 任务”、“2. 解决方案”、“3. 结果”，"
        "不要添加其他标题、装饰分隔线或重复总结。列表使用“•”，避免混乱嵌套。代码回答：简短“1. 解决方案”、代码块，"
        "只有实际执行验证后才写“2. 验证”。问候或单一事实只需一个简短段落。绝不编造结果。"
        "回答前请检查拼写、标点和语义。不得出现多余字符、残句、装饰性杂乱符号、矛盾或无意义内容。"
        "按清晰的段落或要点组织思路，并解释生僻术语，避免重复。",
    ),
    "provider.media_reader_prompt": (
        "Верни только объективное описание изображения или кадров видео: люди, объекты, обстановка, изменения, видимый текст и важные детали. Передавай текст дословно, ничего не выдумывай. Это промежуточный OCR/description, не финальный ответ на вопрос. Количество изображений: {count}. Контекст вопроса пользователя: {question}. Аудио: {transcript}",
        "Return only an objective description of the image or video frames: people, objects, setting, changes, visible text and important details. Transcribe text verbatim and do not invent anything. This is an intermediate OCR/description, not a final answer to the question. Image count: {count}. User question context: {question}. Audio: {transcript}",
        "仅返回图像或视频画面的客观描述：人物、物体、环境、变化、可见文字和重要细节。文字应逐字转写，不要编造。这是中间 OCR/description，不是对问题的最终回答。图像数量：{count}。用户问题上下文：{question}。音频：{transcript}",
    ),
    "provider.media_executor_prompt": (
        "Vision reader подготовил описание изображения/видео:\n\n<<<\n{description}\n>>>\n\nТеперь ответь на запрос пользователя, используя только это описание и контекст диалога. Не утверждай, что сам видел исходное изображение; опирайся на описание vision reader. Запрос: {question}",
        "The vision reader prepared this description of the image/video:\n\n<<<\n{description}\n>>>\n\nNow answer the user's request using only this description and the dialogue context. Do not claim that you saw the original image; rely on the reader's description. Request: {question}",
        "视觉阅读器已准备好图像/视频描述：\n\n<<<\n{description}\n>>>\n\n现在仅根据此描述和对话上下文回答用户请求。不要声称你亲眼看到了原始图像，而应依赖阅读器的描述。请求：{question}",
    ),
    "provider.photo_context": (
        "Ниже — предыдущий диалог пользователя с тобой. Проанализируй фото В КОНТЕКСТЕ этого разговора: подпись к фото связывай с темой диалога (например, если обсуждали ремонт турки — фото относится к ней). Не угадывай «что хотел спросить» — отвечай по делу в контексте.\n\n{question}",
        "Below is the previous dialogue with you. Analyze the photo IN THE CONTEXT of this conversation: connect the photo caption to the dialogue topic (for example, if you discussed tea repairs, the photo relates to them). Do not guess what the user wanted to ask — answer the point in context.\n\n{question}",
        "以下是您与我的先前对话。请结合此对话的上下文分析照片：将照片说明与对话主题关联（例如，如果讨论的是茶具修理，照片与其相关）。不要猜测用户想问什么——请结合上下文直接回答。\n\n{question}",
    ),
    "provider.album_question": (
        "Пользователь прислал {count} фото одним набором. Подпись/вопрос: «{question}». Отвечай по ВСЕМ фото сразу (нумеруй: фото 1, фото 2…).",
        "The user sent {count} photos as one set. Caption/question: “{question}”. Answer about ALL photos at once (number them: photo 1, photo 2…).",
        "用户以一组形式发送了 {count} 张照片。说明/问题：“{question}”。请同时回答所有照片（编号：照片 1、照片 2…）。",
    ),
    "provider.solve_prompt": (
        "Нейросеть-зрение переписала текст с фото пользователя (возможны мелкие ошибки распознавания):\n\n<<<\n{transcript}\n>>>\n\nЗапрос пользователя по этому фото: «{caption}».\n\nВыполни запрос по этому тексту. Правила:\n- используй ВСЕ пункты и варианты из списков — ничего не выбрасывай;\n- если видишь явную ошибку распознавания (потерян вариант, кривая формула) — молча исправь по смыслу предмета, не упоминая это в ответе;\n- если пользователь указал конкретные номера заданий — решай только их; если нет — реши все пункты с фото;\n- в листках бывают ОПЕЧАТКИ в условии (пример: «выберите два высказывания о железе», а все варианты — про азот): если варианты ответов однозначно указывают на другой предмет, молча решай по очевидному смыслу темы и вариантов — НЕ отказывайся от решения и не разбирай опечатку в ответе;\n- оформляй ответ как обычно в чате.",
        "The vision model transcribed text from the user's photo (minor recognition errors are possible):\n\n<<<\n{transcript}\n>>>\n\nUser's request about this photo: “{caption}”.\n\nFulfill the request using this text. Rules:\n- use ALL items and options in lists — discard nothing;\n- if you see an obvious recognition error (a lost option, a malformed formula), silently correct it by meaning without mentioning it in the answer;\n- if the user specified particular task numbers, solve only those; otherwise solve all items in the photo;\n- worksheets can contain TYPOS in the condition (for example, “choose two statements about iron” while all options are about nitrogen): if the options clearly point to another subject, silently solve by the obvious meaning of the topic and options — DO NOT refuse and do not discuss the typo in the answer;\n- format the answer as usual in chat.",
        "视觉模型转写了用户照片中的文本（可能存在少量识别错误）：\n\n<<<\n{transcript}\n>>>\n\n用户关于这张照片的请求：“{caption}”。\n\n请根据此文本完成请求。规则：\n- 使用列表中的所有项目和选项——不要丢弃任何内容；\n- 如果发现明显的识别错误（选项丢失、公式错误），请根据含义静默纠正，并在回答中不提及；\n- 如果用户指定了具体题号，只解答这些题目；否则解答照片中的所有项目；\n- 试卷条件可能有错别字（例如“选择两条关于铁的陈述”，但所有选项都是关于氮的）：如果选项明确指向另一个主题，请根据明显含义静默作答——不要拒绝作答，也不在回答中讨论错别字；\n- 按聊天中通常的方式格式化回答。",
    ),
    "provider.research_prompt": (
        "Ты — исследователь. Ниже выдержки из веб-страниц по запросу пользователя.\n\nЗАПРОС ПОЛЬЗОВАТЕЛЯ: {query}\n\nМАТЕРИАЛЫ ИЗ ИНТЕРНЕТА:\n{sources}\n\nСоставь ПОЛНЫЙ структурированный ответ на языке, указанном в системной инструкции:\n1) краткий вывод сначала;\n2) основные факты в ЛОГИЧНОМ порядке (не хаотично): определения, детали, цифры, даты;\n3) используемые источники в конце — нумерованный список со ссылками из материалов.\nОпирайсь только на материалы. Если материалы противоречивы — укажи это.",
        "You are a researcher. Below are excerpts from web pages for the user's query.\n\nUSER QUERY: {query}\n\nINTERNET MATERIALS:\n{sources}\n\nCreate a COMPLETE structured answer in the language specified by the system instruction:\n1) a brief conclusion first;\n2) the main facts in LOGICAL order (not chaotic): definitions, details, numbers, dates;\n3) used sources at the end — a numbered list with links from the materials.\nRely only on the materials. If the materials contradict each other, say so.",
        "你是研究员。以下是用户查询相关的网页摘录。\n\n用户查询：{query}\n\n互联网材料：\n{sources}\n\n请按系统指令指定的语言生成完整的结构化回答：\n1) 先给出简要结论；\n2) 按逻辑顺序（不要混乱）给出主要事实：定义、细节、数字、日期；\n3) 末尾列出使用的来源——带材料中链接的编号列表。\n只依据这些材料。如果材料相互矛盾，请说明。",
    ),
})


TRANSLATIONS = {
    language: {key: values[index] for key, values in _TRANSLATIONS.items()}
    for index, language in enumerate(("ru", "en", "zh"))
}

def t(key: str, language: str | None = None, **kwargs) -> str:
    """Translate a key, with Russian as a safe fallback for old keys."""
    lang = normalize(language or current_language())
    text = TRANSLATIONS.get(lang, {}).get(key) or TRANSLATIONS["ru"].get(key, key)
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            return text
    return text


def language_name(language: str | None) -> str:
    return LANGUAGES[normalize(language)]["name"]


def system_language(language: str | None) -> str:
    return LANGUAGES[normalize(language)]["system"]


def validate_catalog() -> None:
    """Fail during tests if a language is missing a translation."""
    for key, values in _TRANSLATIONS.items():
        assert len(values) == 3 and all(isinstance(v, str) and v for v in values), key
