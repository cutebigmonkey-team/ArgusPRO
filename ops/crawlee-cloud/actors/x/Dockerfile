# Multi-arch (amd64/arm64). Cheerio only — no Playwright/Chromium (amd64-only images).
FROM apify/actor-node:20
COPY package*.json ./
RUN npm install --omit=dev --omit=optional
COPY . ./
CMD npm start --silent
