#include "LoginPage.h"

#include "core/Dom.h"
#include "core/Router.h"
#include "core/Routes.h"
#include "core/Store.h"

using emscripten::val;

namespace argus::pages::LoginPage {

namespace {

bool g_passwordVisible = false;
val g_root = val::undefined();

const char *kCrosshairSvg =
    "<svg width=\"18\" height=\"18\" viewBox=\"0 0 24 24\" fill=\"none\" "
    "stroke=\"#60a5fa\" stroke-width=\"1.6\">"
    "<circle cx=\"12\" cy=\"12\" r=\"8\"/>"
    "<circle cx=\"12\" cy=\"12\" r=\"3.2\"/>"
    "<line x1=\"12\" y1=\"1.5\" x2=\"12\" y2=\"5.5\"/>"
    "<line x1=\"12\" y1=\"18.5\" x2=\"12\" y2=\"22.5\"/>"
    "<line x1=\"1.5\" y1=\"12\" x2=\"5.5\" y2=\"12\"/>"
    "<line x1=\"18.5\" y1=\"12\" x2=\"22.5\" y2=\"12\"/>"
    "</svg>";

void buildLeftPanel(val parent)
{
    val left = dom::createEl("div", "login__left");

    val brand = dom::createEl("div", "login__brand");
    val logoBox = dom::createEl("div", "login__logo-box");
    dom::setHtml(logoBox, kCrosshairSvg);
    dom::appendChild(brand, logoBox);
    val brandText = dom::createEl("span", "login__brand-text");
    dom::setText(brandText, "ARGUS");
    dom::appendChild(brand, brandText);
    dom::appendChild(left, brand);

    val headline = dom::createEl("h1", "login__headline");
    dom::setHtml(headline, "Система моніторингу<br/><span class=\"login__headline-accent\">"
                            "відкритих джерел</span>");
    dom::appendChild(left, headline);

    val subtext = dom::createEl("p", "login__subtext");
    dom::setText(subtext,
                 "Комплексна платформа збору, аналізу та візуалізації публікацій "
                 "з відкритих джерел у режимі, наближеному до реального часу.");
    dom::appendChild(left, subtext);

    val features = dom::createEl("ul", "login__features");
    const char *items[] = {
        "Моніторинг 1000+ джерел",
        "Аналіз тональності публікацій",
        "Звіти та аналітика подій",
        "Інтерактивна карта",
    };
    for (const char *text : items)
    {
        val li = dom::createEl("li", "login__feature");
        val dot = dom::createEl("span", "login__feature-dot");
        dom::appendChild(li, dot);
        val span = dom::createEl("span");
        dom::setText(span, text);
        dom::appendChild(li, span);
        dom::appendChild(features, li);
    }
    dom::appendChild(left, features);

    dom::appendChild(parent, left);
}

void buildRightPanel(val parent)
{
    val right = dom::createEl("div", "login__right");
    val formWrap = dom::createEl("div", "login__form-wrap");

    val title = dom::createEl("h2", "login__title");
    dom::setText(title, "Вхід до системи");
    dom::appendChild(formWrap, title);

    val subtitle = dom::createEl("p", "login__form-subtitle");
    dom::setText(subtitle, "Введіть облікові дані для доступу");
    dom::appendChild(formWrap, subtitle);

    val form = dom::createEl("form", "login__form");

    val loginLabel = dom::createEl("label", "form-label");
    dom::setText(loginLabel, "Логін");
    val loginInput = dom::createEl("input", "form-input");
    dom::setAttr(loginInput, "type", "text");
    dom::setAttr(loginInput, "placeholder", "user@dsns.gov.ua");
    dom::setAttr(loginInput, "autocomplete", "username");
    dom::appendChild(form, loginLabel);
    dom::appendChild(form, loginInput);

    val pwdLabel = dom::createEl("label", "form-label");
    dom::setText(pwdLabel, "Пароль");
    val pwdWrap = dom::createEl("div", "login__password-wrap");
    val pwdInput = dom::createEl("input", "form-input");
    dom::setAttr(pwdInput, "type", g_passwordVisible ? "text" : "password");
    dom::setAttr(pwdInput, "placeholder", "••••••••");
    dom::setAttr(pwdInput, "autocomplete", "current-password");
    val toggleBtn = dom::createEl("button", "login__password-toggle");
    dom::setAttr(toggleBtn, "type", "button");
    dom::appendChild(toggleBtn, dom::icon(g_passwordVisible ? "eye-off" : "eye", 18));
    dom::appendChild(pwdWrap, pwdInput);
    dom::appendChild(pwdWrap, toggleBtn);
    dom::appendChild(form, pwdLabel);
    dom::appendChild(form, pwdWrap);

    dom::on(toggleBtn, "click", [](val) {
        g_passwordVisible = !g_passwordVisible;
        mount(g_root);
    });

    val submitBtn = dom::createEl("button", "login__submit");
    dom::setAttr(submitBtn, "type", "submit");
    dom::setText(submitBtn, "Увійти");
    dom::appendChild(form, submitBtn);

    dom::on(form, "submit", [](val event) {
        event.call<void>("preventDefault");
        store::setAuthed(true);
        Router::instance().navigate(routes::kHome);
    });

    dom::appendChild(formWrap, form);

    val footer = dom::createEl("p", "login__footer");
    dom::setText(footer, "Виникли проблеми? Зверніться до адміністратора системи.");
    dom::appendChild(formWrap, footer);

    dom::appendChild(right, formWrap);
    dom::appendChild(parent, right);
}

}  // namespace

void mount(val root)
{
    g_root = root;
    dom::empty(root);
    val page = dom::createEl("div", "login");
    buildLeftPanel(page);
    buildRightPanel(page);
    dom::appendChild(root, page);
}

}  // namespace argus::pages::LoginPage
