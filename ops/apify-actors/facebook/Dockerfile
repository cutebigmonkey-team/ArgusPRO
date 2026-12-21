# Multi-arch (amd64/arm64). Cheerio only — no headed browser runtimes (architecture-locked images).
FROM apify/actor-node:20
COPY package*.json ./
RUN npm install --omit=dev --omit=optional
COPY . ./
CMD npm start --silent
