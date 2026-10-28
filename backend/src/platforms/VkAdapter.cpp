#include "PlatformAdapter.h"

namespace argus::browser {

std::unique_ptr<PlatformAdapter> makeVkAdapter()
{
    AdapterSpec spec;
    spec.platform = "vk";
    spec.cookieEnvironment = "VK_COOKIES_PATH";
    spec.allowedHosts = {"vk.com", ".vk.com", "vk.ru", ".vk.ru"};
    spec.selectors = {".post", ".wall_item", "a[href*='wall']"};
    spec.networkUrlNeedles = {"wall.get", "al_wall.php"};
    spec.scrollSteps = 20;
    spec.scrollPauseMs = 1500;
    // Extract only the authored post body. `.post_info`/`el.innerText` also
    // contain localized VK chrome (likes, shares, comments), which previously
    // made a Russian image-only post appear as Ukrainian interface text.
    spec.extractionExpression = R"JS((()=>Array.from(document.querySelectorAll(".post,.wall_item,article")).map((el)=>{const a=el.querySelector("a[href*='wall']");const t=el.querySelector('time,.rel_date');const body=el.querySelector('.wall_post_text,.wall_post_text_zoomable,.pi_text,.post_text,[data-testid="post_text"]');const text=(body?.innerText||'').replace(/\n?(Показати ще|Показать ещё|Show more)\s*$/i,'').trim();return {url:a?.href||'',text,publishedAt:t?.getAttribute('datetime')||t?.getAttribute('time')||'',images:Array.from(el.querySelectorAll('img[src]')).map(x=>x.src).slice(0,8),videos:Array.from(el.querySelectorAll('video[src],video[poster]')).map(x=>x.src||x.poster).filter(Boolean).slice(0,4)}}).filter(x=>x.url))())JS";
    spec.canonicalizer = [hosts = spec.allowedHosts](const std::string &url) {
        if (!allowedHttpUrl(url, hosts)) return std::pair<std::string, std::string>{};
        const std::string owner = regexCapture(url, R"(wall(-?\d+)_(\d+))", 1);
        const std::string post = regexCapture(url, R"(wall(-?\d+)_(\d+))", 2);
        if (owner.empty() || post.empty()) return std::pair<std::string, std::string>{};
        return std::make_pair("vk:" + owner + ":" + post,
                              "https://vk.com/wall" + owner + "_" + post);
    };
    return makeDomAdapter(std::move(spec));
}

}  // namespace argus::browser
