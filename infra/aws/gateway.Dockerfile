# Builds the review screens, then serves them with nginx (infra/aws/nginx.conf). Build context: frontend/.
FROM node:22-slim AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ENV VITE_USE_MOCKS=false VITE_API_BASE_URL=/api/v1
RUN npm run build

FROM nginx:1.28-alpine
COPY --from=build /app/dist /usr/share/nginx/html
