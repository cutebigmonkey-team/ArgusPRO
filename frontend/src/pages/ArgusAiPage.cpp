#include "ArgusAiPage.h"

#include "components/Drawer.h"
#include "components/QueryState.h"
#include "core/DateUtil.h"
#include "core/Dom.h"
#include "core/EventBridge.h"
#include "core/Fetch.h"
#include "core/Models.h"
#include "core/Toast.h"

#include <algorithm>
#include <cctype>
#include <emscripten/html5.h>
#include <vector>

using emscripten::val;
using argus::models::Post;

namespace argus::pages::ArgusAiPage {

namespace {

struct Suggestion
{
    std::string id, title, desc, icon, prompt;
};
struct Message
{
    std::string id, role, content, createdAt;
    int usedPostCount = 0;
    std::vector<int> usedPostIndices;  // indices into g_posts
};
struct Conversation
{
    std::string id, title, createdAt;
    std::vector<Message> messages;
};
struct DemoReply
{
    std::string match, reply;
};

val g_main = val::undefined();
std::vector<Suggestion> g_suggestions;
std::vector<DemoReply> g_demoReplies;
std::vector<Conversation> g_conversations;
std::vector<Post> g_posts;
std::string g_activeConversationId;
bool g_loading = true;
bool g_error = false;
bool g_isSending = false;
int g_idCounter = 9000;
val g_transcriptEl = val::undefined();

std::string lower(const std::string &s)
{
    std::string out = s;
    std::transform(out.begin(), out.end(), out.begin(), [](unsigned char c) { return std::tolower(c); });
    return out;
}

Conversation *activeConversation()
{
    for (auto &c : g_conversations)
        if (c.id == g_activeConversationId) return &c;
    return nullptr;
}

std::string nowIso()
{
    return val::global("Date").new_().call<val>("toISOString").as<std::string>();
}

std::string formatTime(const std::string &iso)
{
    if (iso.size() < 16) return "";
    return iso.substr(11, 5);
}

const DemoReply &pickReply(const std::string &userText)
{
    const std::string q = lower(userText);
    for (const auto &r : g_demoReplies)
    {
        if (!r.match.empty() && q.find(r.match) != std::string::npos) return r;
    }
    for (const auto &r : g_demoReplies)
        if (r.match.empty()) return r;
    static DemoReply fallback{"", "Демонстраційна відповідь ARGUS_AI."};
    return fallback;
}

void render();
void scrollToBottom()
{
    if (g_transcriptEl.isUndefined() || g_transcriptEl.isNull()) return;
    g_transcriptEl.set("scrollTop", g_transcriptEl["scrollHeight"]);
}

void openSourcesDrawer(const std::vector<int> &postIndices)
{
    components::DrawerHandle drawer = components::openDrawer("Використані джерела (тестові)");
    if (postIndices.empty())
    {
        val empty = dom::createEl("p");
        dom::setText(empty, "Для цієї відповіді тестові джерела не додавалися.");
        dom::appendChild(drawer.body, empty);
    }
    for (int idx : postIndices)
    {
        if (idx < 0 || idx >= static_cast<int>(g_posts.size())) continue;
        const Post &p = g_posts[idx];
        val card = dom::createEl("div", "ai-grounding__item");
        val head = dom::createEl("div", "ai-grounding__item-head");
        val strong = dom::createEl("strong");
        dom::setText(strong, p.sourceName.empty() ? "Джерело" : p.sourceName);
        dom::appendChild(head, strong);
        val date = dom::createEl("span");
        dom::setText(date, dateutil::relativeFromNow(p.publishedAt));
        dom::appendChild(head, date);
        dom::appendChild(card, head);
        val excerpt = dom::createEl("div");
        dom::setStyle(excerpt, "margin-top", "4px");
        dom::setText(excerpt, p.text.size() > 160 ? p.text.substr(0, 160) + "…" : p.text);
        dom::appendChild(card, excerpt);
        if (!p.url.empty())
        {
            val link = dom::createEl("a");
            dom::setStyle(link, "color", "var(--blue-600)");
            dom::setStyle(link, "font-size", "11px");
            dom::setStyle(link, "display", "inline-block");
            dom::setStyle(link, "margin-top", "4px");
            dom::setAttr(link, "href", p.url);
            dom::setAttr(link, "target", "_blank");
            dom::setAttr(link, "rel", "noopener noreferrer");
            dom::setText(link, "Відкрити оригінал →");
            dom::appendChild(card, link);
        }
        dom::appendChild(drawer.body, card);
    }
    val closeBtn = dom::createEl("button", "btn btn--secondary");
    dom::setText(closeBtn, "Закрити");
    dom::on(closeBtn, "click", [overlay = drawer.overlay](val) mutable { components::closeDrawer(overlay); });
    dom::appendChild(drawer.footer, closeBtn);
}

void sendMessage(const std::string &text);

val buildMessageBubble(const Message &msg)
{
    const bool isUser = msg.role == "user";
    val row = dom::createEl("div", std::string("ai-message-row") + (isUser ? " ai-message-row--user" : ""));

    if (!isUser)
    {
        val avatar = dom::createEl("div", "ai-avatar ai-avatar--assistant");
        dom::appendChild(avatar, dom::icon("bot", 16));
        dom::appendChild(row, avatar);
    }

    val col = dom::createEl("div", "ai-message-col");
    val bubble = dom::createEl("div", std::string("ai-bubble") + (isUser ? " ai-bubble--user" : " ai-bubble--assistant"));
    dom::setText(bubble, msg.content);
    dom::appendChild(col, bubble);

    val meta = dom::createEl("div", "ai-message-meta");
    val time = dom::createEl("span");
    dom::setText(time, formatTime(msg.createdAt));
    dom::appendChild(meta, time);
    val actions = dom::createEl("div", "ai-message-actions");
    val copyBtn = dom::createEl("button", "ai-message-action-btn");
    dom::appendChild(copyBtn, dom::icon("copy", 11));
    val copyText = dom::createEl("span");
    dom::setText(copyText, "Копіювати");
    dom::appendChild(copyBtn, copyText);
    dom::on(copyBtn, "click", [content = msg.content](val) {
        val navigator = val::global("navigator");
        if (!navigator["clipboard"].isUndefined())
        {
            navigator["clipboard"].call<val>("writeText", content);
            toast::show("Скопійовано", toast::Kind::Success);
        }
    });
    dom::appendChild(actions, copyBtn);
    if (!isUser)
    {
        val repeatBtn = dom::createEl("button", "ai-message-action-btn");
        dom::appendChild(repeatBtn, dom::icon("rotate-ccw", 11));
        val repeatText = dom::createEl("span");
        dom::setText(repeatText, "Повторити");
        dom::appendChild(repeatBtn, repeatText);
        dom::on(repeatBtn, "click", [](val) {
            Conversation *conv = activeConversation();
            if (!conv) return;
            for (auto it = conv->messages.rbegin(); it != conv->messages.rend(); ++it)
            {
                if (it->role == "user")
                {
                    sendMessage(it->content);
                    break;
                }
            }
        });
        dom::appendChild(actions, repeatBtn);
    }
    dom::appendChild(meta, actions);
    dom::appendChild(col, meta);

    if (!isUser && msg.usedPostCount > 0)
    {
        val grounding = dom::createEl("div", "ai-grounding");
        val summary = dom::createEl("div", "ai-grounding__summary");
        val text = dom::createEl("span");
        dom::setText(text, "Використані тестові пости: " + std::to_string(msg.usedPostCount));
        dom::appendChild(summary, text);
        val toggle = dom::createEl("button", "ai-grounding__toggle");
        dom::appendChild(toggle, dom::icon("search", 12));
        val toggleText = dom::createEl("span");
        dom::setText(toggleText, "Джерела");
        dom::appendChild(toggle, toggleText);
        dom::on(toggle, "click", [indices = msg.usedPostIndices](val) { openSourcesDrawer(indices); });
        dom::appendChild(summary, toggle);
        dom::appendChild(grounding, summary);
        dom::appendChild(col, grounding);
    }

    dom::appendChild(row, col);

    if (isUser)
    {
        val avatar = dom::createEl("div", "ai-avatar ai-avatar--user");
        dom::appendChild(avatar, dom::icon("user", 16));
        dom::appendChild(row, avatar);
    }
    return row;
}

val buildTypingIndicator()
{
    val row = dom::createEl("div", "ai-message-row");
    val avatar = dom::createEl("div", "ai-avatar ai-avatar--assistant");
    dom::appendChild(avatar, dom::icon("bot", 16));
    dom::appendChild(row, avatar);
    val bubble = dom::createEl("div", "ai-bubble ai-bubble--assistant ai-typing-bubble");
    val label = dom::createEl("span");
    dom::setText(label, "ARGUS_AI друкує");
    dom::appendChild(bubble, label);
    val dots = dom::createEl("span", "ai-typing-dots");
    for (int i = 0; i < 3; ++i) dom::appendChild(dots, dom::createEl("span", "ai-typing-dot"));
    dom::appendChild(bubble, dots);
    dom::appendChild(row, bubble);
    return row;
}

void finishSend(std::string userText)
{
    Conversation *conv = activeConversation();
    if (!conv) return;

    const DemoReply &reply = pickReply(userText);
    Message m;
    m.id = "m-" + std::to_string(++g_idCounter);
    m.role = "assistant";
    m.content = reply.reply;
    m.createdAt = nowIso();
    if (!g_posts.empty() && !reply.match.empty())
    {
        const int n = std::min<int>(3, static_cast<int>(g_posts.size()));
        for (int i = 0; i < n; ++i)
        {
            m.usedPostIndices.push_back((g_idCounter * 7 + i * 13) % static_cast<int>(g_posts.size()));
        }
        m.usedPostCount = n;
    }
    conv->messages.push_back(m);
    g_isSending = false;
    render();
    scrollToBottom();
}

void sendMessage(const std::string &text)
{
    if (text.empty() || g_isSending) return;
    Conversation *conv = activeConversation();
    if (!conv)
    {
        Conversation c;
        c.id = "conv-new-" + std::to_string(++g_idCounter);
        c.title = text.size() > 48 ? text.substr(0, 48) + "…" : text;
        c.createdAt = nowIso();
        g_conversations.insert(g_conversations.begin(), c);
        g_activeConversationId = c.id;
        conv = activeConversation();
    }
    Message m;
    m.id = "m-" + std::to_string(++g_idCounter);
    m.role = "user";
    m.content = text;
    m.createdAt = nowIso();
    conv->messages.push_back(m);
    g_isSending = true;
    render();
    scrollToBottom();

    emscripten_set_timeout(
        [](void *userData) {
            auto *text = static_cast<std::string *>(userData);
            finishSend(*text);
            delete text;
        },
        650, new std::string(text));
}

val buildWelcome()
{
    val wrap = dom::createEl("div", "ai-welcome");
    val icon = dom::createEl("div", "ai-welcome__icon");
    dom::appendChild(icon, dom::icon("sparkles", 30));
    dom::appendChild(wrap, icon);
    val title = dom::createEl("h2", "ai-welcome__title");
    dom::setText(title, "Чим можу допомогти?");
    dom::appendChild(wrap, title);
    val subtitle = dom::createEl("p", "ai-welcome__subtitle");
    dom::setText(subtitle, "Поставте запитання або оберіть готовий сценарій для роботи з тестовими даними ARGUS.");
    dom::appendChild(wrap, subtitle);

    val grid = dom::createEl("div", "ai-suggestions");
    for (const auto &s : g_suggestions)
    {
        val card = dom::createEl("button", "ai-suggestion-card");
        val iconBox = dom::createEl("div", "ai-suggestion-card__icon");
        dom::appendChild(iconBox, dom::icon(s.icon, 16));
        dom::appendChild(card, iconBox);
        val text = dom::createEl("div");
        val titleEl = dom::createEl("div", "ai-suggestion-card__title");
        dom::setText(titleEl, s.title);
        dom::appendChild(text, titleEl);
        val descEl = dom::createEl("div", "ai-suggestion-card__desc");
        dom::setText(descEl, s.desc);
        dom::appendChild(text, descEl);
        dom::appendChild(card, text);
        dom::on(card, "click", [prompt = s.prompt](val) { sendMessage(prompt); });
        dom::appendChild(grid, card);
    }
    dom::appendChild(wrap, grid);
    return wrap;
}

val buildSidebar()
{
    val sidebar = dom::createEl("div", "ai-sidebar");

    val newChatBtn = dom::createEl("button", "ai-new-chat-btn");
    dom::appendChild(newChatBtn, dom::icon("plus", 16));
    val newChatText = dom::createEl("span");
    dom::setText(newChatText, "Новий чат");
    dom::appendChild(newChatBtn, newChatText);
    dom::on(newChatBtn, "click", [](val) {
        Conversation c;
        c.id = "conv-new-" + std::to_string(++g_idCounter);
        c.title = "Новий чат";
        c.createdAt = nowIso();
        g_conversations.insert(g_conversations.begin(), c);
        g_activeConversationId = c.id;
        render();
    });
    dom::appendChild(sidebar, newChatBtn);

    val card = dom::createEl("div", "ai-sessions-card");
    val label = dom::createEl("div", "ai-sessions-card__label");
    dom::setText(label, "Історія чатів");
    dom::appendChild(card, label);

    if (g_conversations.empty())
    {
        val empty = dom::createEl("p", "ai-session-empty");
        dom::setText(empty, "Немає збережених чатів");
        dom::appendChild(card, empty);
    }
    else
    {
        val list = dom::createEl("div", "ai-session-list");
        for (const auto &c : g_conversations)
        {
            val item = dom::createEl(
                "div", std::string("ai-session-item") +
                           (c.id == g_activeConversationId ? " ai-session-item--active" : ""));
            val titleBtn = dom::createEl("button", "ai-session-item__title");
            dom::appendChild(titleBtn, dom::icon("message-square", 13));
            val titleText = dom::createEl("span", "ai-session-item__title-text");
            dom::setText(titleText, c.title.empty() ? "Новий чат" : c.title);
            dom::appendChild(titleBtn, titleText);
            dom::on(titleBtn, "click", [id = c.id](val) {
                g_activeConversationId = id;
                render();
            });
            dom::appendChild(item, titleBtn);

            val deleteBtn = dom::createEl("button", "ai-session-item__delete");
            dom::appendChild(deleteBtn, dom::icon("trash-2", 13));
            dom::on(deleteBtn, "click", [id = c.id](val event) {
                event.call<void>("stopPropagation");
                g_conversations.erase(std::remove_if(g_conversations.begin(), g_conversations.end(),
                                                      [&](const Conversation &cc) { return cc.id == id; }),
                                       g_conversations.end());
                if (g_activeConversationId == id)
                    g_activeConversationId = g_conversations.empty() ? "" : g_conversations.front().id;
                render();
            });
            dom::appendChild(item, deleteBtn);
            dom::appendChild(list, item);
        }
        dom::appendChild(card, list);
    }
    dom::appendChild(sidebar, card);
    return sidebar;
}

val buildInputBar()
{
    val bar = dom::createEl("div", "ai-input-bar");

    val toolbarRow = dom::createEl("div", "ai-toolbar-row");
    val demoBadge = dom::createEl("span", "ai-demo-banner");
    dom::setText(demoBadge, "Демонстраційний режим — AI не підключено");
    dom::appendChild(toolbarRow, demoBadge);

    val clearBtn = dom::createEl("button", "ai-toolbar-btn");
    dom::appendChild(clearBtn, dom::icon("eraser", 14));
    val clearText = dom::createEl("span");
    dom::setText(clearText, "Очистити чат");
    dom::appendChild(clearBtn, clearText);
    Conversation *conv = activeConversation();
    if (!conv || conv->messages.empty()) dom::setAttr(clearBtn, "disabled", "true");
    dom::on(clearBtn, "click", [](val) {
        Conversation *c = activeConversation();
        if (c)
        {
            c->messages.clear();
            render();
        }
    });
    dom::appendChild(toolbarRow, clearBtn);
    dom::appendChild(bar, toolbarRow);

    val wrap = dom::createEl("div", "ai-input-wrap");
    val textarea = dom::createEl("textarea", "ai-textarea");
    dom::setAttr(textarea, "placeholder", "Напишіть повідомлення...");
    dom::setAttr(textarea, "rows", "1");
    if (g_isSending) dom::setAttr(textarea, "disabled", "true");
    dom::appendChild(wrap, textarea);

    val sendBtn = dom::createEl("button", "ai-send-btn");
    dom::appendChild(sendBtn, dom::icon("send", 17));
    if (g_isSending) dom::setAttr(sendBtn, "disabled", "true");
    dom::appendChild(wrap, sendBtn);
    dom::appendChild(bar, wrap);

    dom::on(sendBtn, "click", [textarea](val) mutable {
        const std::string text = dom::val2str(textarea["value"]);
        if (!text.empty())
        {
            textarea.set("value", std::string(""));
            sendMessage(text);
        }
    });
    dom::on(textarea, "keydown", [textarea](val event) mutable {
        const std::string key = dom::val2str(event["key"]);
        if (key == "Enter" && !event["shiftKey"].as<bool>())
        {
            event.call<void>("preventDefault");
            const std::string text = dom::val2str(textarea["value"]);
            if (!text.empty())
            {
                textarea.set("value", std::string(""));
                sendMessage(text);
            }
        }
    });

    val footer = dom::createEl("div", "ai-input-footer");
    dom::setText(footer, "ARGUS_AI може помилятися. Це демонстраційний режим без підключення реальної моделі.");
    dom::appendChild(bar, footer);

    return bar;
}

void render()
{
    dom::empty(g_main);

    val header = dom::createEl("div", "page-header");
    val left = dom::createEl("div");
    dom::setStyle(left, "display", "flex");
    dom::setStyle(left, "align-items", "flex-start");
    dom::setStyle(left, "gap", "14px");
    val iconBox = dom::createEl("div", "ai-header__icon");
    dom::appendChild(iconBox, dom::icon("sparkles", 22));
    dom::appendChild(left, iconBox);
    val headerText = dom::createEl("div");
    val titleEl = dom::createEl("h1", "page-header__title");
    dom::setText(titleEl, "ARGUS_AI");
    dom::appendChild(headerText, titleEl);
    val subtitleEl = dom::createEl("p");
    dom::setStyle(subtitleEl, "font-size", "13px");
    dom::setStyle(subtitleEl, "color", "var(--text-muted)");
    dom::setStyle(subtitleEl, "margin-top", "4px");
    dom::setText(subtitleEl, "Інтерактивний чат ARGUS_AI (демонстраційний режим).");
    dom::appendChild(headerText, subtitleEl);
    dom::appendChild(left, headerText);
    dom::appendChild(header, left);

    val statusPill = dom::createEl("span", "ai-status-pill ai-status-pill--warn");
    dom::appendChild(statusPill, dom::createEl("span", "ai-status-pill__dot"));
    val statusText = dom::createEl("span");
    dom::setText(statusText, "AI не підключено");
    dom::appendChild(statusPill, statusText);
    dom::appendChild(header, statusPill);
    dom::appendChild(g_main, header);

    if (g_loading)
    {
        dom::appendChild(g_main, components::loadingState("Завантаження ARGUS_AI..."));
        return;
    }
    if (g_error)
    {
        dom::appendChild(g_main,
                          components::errorState("Не вдалося завантажити дані", "Перевірте, що сервер запущений"));
        return;
    }

    val layout = dom::createEl("div", "ai-layout");
    dom::appendChild(layout, buildSidebar());

    val panel = dom::createEl("div", "ai-chat-panel");
    Conversation *conv = activeConversation();
    if (!conv || conv->messages.empty())
    {
        dom::appendChild(panel, buildWelcome());
    }
    else
    {
        val transcript = dom::createEl("div", "ai-transcript");
        g_transcriptEl = transcript;
        for (const auto &m : conv->messages) dom::appendChild(transcript, buildMessageBubble(m));
        if (g_isSending) dom::appendChild(transcript, buildTypingIndicator());
        dom::appendChild(panel, transcript);
    }
    dom::appendChild(panel, buildInputBar());
    dom::appendChild(layout, panel);
    dom::appendChild(g_main, layout);

    scrollToBottom();
}

}  // namespace

void mount(val main)
{
    g_main = main;
    g_isSending = false;
    g_loading = true;
    g_error = false;
    render();

    const int myEpoch = EventBridge::instance().epoch();
    fetch::getJson("/fixtures/posts.json", [myEpoch](bool ok, nlohmann::json body, int) {
        if (EventBridge::instance().epoch() != myEpoch) return;
        if (ok && body.contains("posts"))
        {
            g_posts.clear();
            for (const auto &p : body["posts"]) g_posts.push_back(models::parsePost(p));
        }

        fetch::getJson("/fixtures/ai-conversations.json", [myEpoch](bool ok2, nlohmann::json body2, int) {
            if (EventBridge::instance().epoch() != myEpoch) return;
            g_loading = false;
            if (!ok2)
            {
                g_error = true;
                render();
                return;
            }
            g_suggestions.clear();
            if (body2.contains("suggestions"))
                for (const auto &s : body2["suggestions"])
                    g_suggestions.push_back({s.value("id", ""), s.value("title", ""), s.value("desc", ""),
                                              s.value("icon", "sparkles"), s.value("prompt", "")});
            g_demoReplies.clear();
            if (body2.contains("demoReplies"))
                for (const auto &r : body2["demoReplies"])
                    g_demoReplies.push_back({r.value("match", ""), r.value("reply", "")});
            g_conversations.clear();
            if (body2.contains("conversations"))
            {
                for (const auto &c : body2["conversations"])
                {
                    Conversation conv;
                    conv.id = c.value("id", "");
                    conv.title = c.value("title", "");
                    conv.createdAt = c.value("createdAt", "");
                    if (c.contains("messages"))
                        for (const auto &m : c["messages"])
                        {
                            Message msg;
                            msg.id = m.value("id", "");
                            msg.role = m.value("role", "user");
                            msg.content = m.value("content", "");
                            msg.createdAt = m.value("createdAt", "");
                            msg.usedPostCount = m.value("usedPostCount", 0);
                            conv.messages.push_back(msg);
                        }
                    g_conversations.push_back(conv);
                }
            }
            render();
        });
    });
}

}  // namespace argus::pages::ArgusAiPage
