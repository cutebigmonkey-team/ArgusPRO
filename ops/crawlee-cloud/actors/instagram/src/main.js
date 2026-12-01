import { Actor } from 'apify';
import { CheerioCrawler, Dataset } from 'crawlee';

await Actor.init();
const input = (await Actor.getInput()) || {};
const startUrls = [];
for (const key of ['startUrls', 'urls', 'postUrls', 'targets']) {
  const value = input[key];
  if (!value) continue;
  if (Array.isArray(value)) {
    for (const row of value) {
      if (typeof row === 'string') startUrls.push({ url: row });
      else if (row && typeof row.url === 'string') startUrls.push({ url: row.url });
    }
  }
}
if (Array.isArray(input.usernames)) {
  for (const user of input.usernames) {
    if (typeof user === 'string' && user.trim()) {
      startUrls.push({ url: `https://www.threads.com/@${user.trim()}` });
    }
  }
}
if (Array.isArray(input.handles)) {
  for (const handle of input.handles) {
    if (typeof handle === 'string' && handle.trim()) {
      startUrls.push({ url: `https://x.com/${handle.trim()}` });
    }
  }
}
if (!startUrls.length && typeof input.url === 'string') startUrls.push({ url: input.url });
const limit = Number(input.resultsLimit || input.maxPosts || input.maxItems || input.resultsPerPage || input.maxResults || 5);
const includeComments = Boolean(input.includeComments || input.includeReplies);
const maxComments = Number(input.maxComments || input.maxCommentsPerPost || input.maxRepliesPerPost || 20);

if (!startUrls.length) {
  throw new Error('No public start URLs provided');
}

const crawler = new CheerioCrawler({
  maxRequestsPerCrawl: Math.max(1, Math.min(20, limit + 2)),
  async requestHandler({ request, $, log }) {
    const title = $('meta[property="og:title"]').attr('content') || $('title').text() || '';
    const text = $('meta[property="og:description"]').attr('content') || $('meta[name="description"]').attr('content') || title;
    const image = $('meta[property="og:image"]').attr('content') || '';
    const url = $('meta[property="og:url"]').attr('content') || request.loadedUrl || request.url;
    const comments = [];
    if (includeComments) {
      $('a[href*="comment"], [data-testid*="reply"], .reply, .comment').each((i, el) => {
        if (comments.length >= maxComments) return false;
        const commentText = $(el).text().replace(/\s+/g, ' ').trim();
        if (commentText && commentText.length > 2 && commentText.length < 2000) {
          comments.push({ id: `public-${i}`, text: commentText, public: true });
        }
      });
    }
    if (!text && !image) {
      log.warning(`No public metadata at ${url}`);
      return;
    }
    await Dataset.pushData({
      id: Buffer.from(url).toString('base64url').slice(0, 24),
      url,
      text,
      caption: text,
      timestamp: new Date().toISOString(),
      mediaUrls: image ? [image] : [],
      comments,
      platform: 'instagram',
      anonymous: true,
    });
  },
});

await crawler.run(startUrls.slice(0, Math.max(1, limit)));
await Actor.exit();
