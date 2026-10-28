#include "PlatformAdapter.h"

namespace argus::browser {

std::unique_ptr<PlatformAdapter> makeXAdapter()
{
    AdapterSpec spec;
    spec.platform = "x";
    spec.cookieEnvironment = "X_COOKIES_PATH";
    spec.allowedHosts = {"x.com", "www.x.com", "twitter.com", "www.twitter.com"};
    spec.selectors = {"article[data-testid='tweet']", "a[href*='/status/']"};
    spec.networkUrlNeedles = {"UserTweets", "UserMedia", "/graphql/"};
    spec.scrollSteps = 60;
    spec.scrollPauseMs = 1500;
    spec.extractionExpression = R"JS((()=>Array.from(document.querySelectorAll("article[data-testid='tweet'],article")).map((el)=>{const a=el.querySelector("a[href*='/status/']");const t=el.querySelector('time');const text=el.querySelector("[data-testid='tweetText']")?.innerText||el.innerText||'';return {url:a?.href||'',text:text.trim(),publishedAt:t?.getAttribute('datetime')||'',images:Array.from(el.querySelectorAll("[data-testid='tweetPhoto'] img,img[src*='twimg']")).map(x=>x.src).slice(0,8),videos:Array.from(el.querySelectorAll('video[poster],video source[src]')).map(x=>x.src||x.poster).filter(Boolean).slice(0,4)}}).filter(x=>x.url))())JS";
    spec.canonicalizer = [hosts = spec.allowedHosts](const std::string &url) {
        if (!allowedHttpUrl(url, hosts)) return std::pair<std::string, std::string>{};
        const std::string id = regexCapture(url, R"(/status/(\d+))");
        if (id.empty()) return std::pair<std::string, std::string>{};
        const std::string handle = regexCapture(url, R"(https?://[^/]+/([^/?#]+)/status/\d+)");
        return std::make_pair("x:" + id, "https://x.com/" + (handle.empty() ? "i" : handle) + "/status/" + id);
    };
    return makeDomAdapter(std::move(spec));
}

}  // namespace argus::browser
