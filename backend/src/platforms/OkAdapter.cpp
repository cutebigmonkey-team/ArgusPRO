#include "PlatformAdapter.h"

namespace argus::browser {

std::unique_ptr<PlatformAdapter> makeOkAdapter()
{
    AdapterSpec spec;
    spec.platform = "ok";
    spec.cookieEnvironment = "OK_COOKIES_PATH";
    spec.allowedHosts = {"ok.ru", "www.ok.ru", "m.ok.ru"};
    spec.selectors = {".feed-w", ".topic-text_content", "a[href*='/topic/']"};
    spec.networkUrlNeedles = {"cmd=PopLayerStatuses", "st.cmd"};
    spec.scrollSteps = 20;
    spec.scrollPauseMs = 1500;
    spec.extractionExpression = R"JS((()=>Array.from(document.querySelectorAll(".feed-w,.lst_i,.group-feed_w,.entity-list_i,article")).map((el)=>{const a=el.querySelector("a[href*='/topic/'],a[href*='/statuses/']");const t=el.querySelector('time,[data-time],[data-date]');const raw=t?.getAttribute('datetime')||t?.getAttribute('data-time')||t?.getAttribute('data-date')||'';return {url:a?.href||'',text:(el.innerText||'').trim(),publishedAt:/^\d+$/.test(raw)?new Date(Number(raw)*1000).toISOString():raw,images:Array.from(el.querySelectorAll('img[src]')).map(x=>x.src).slice(0,8),videos:[]}}).filter(x=>x.url))())JS";
    spec.canonicalizer = [hosts = spec.allowedHosts](const std::string &url) {
        if (!allowedHttpUrl(url, hosts)) return std::pair<std::string, std::string>{};
        const std::string id = regexCapture(url, R"(/(?:topic|statuses)/(\d+))");
        if (id.empty()) return std::pair<std::string, std::string>{};
        return std::make_pair("ok:" + id, stripQueryAndFragment(url));
    };
    return makeDomAdapter(std::move(spec));
}

}  // namespace argus::browser
