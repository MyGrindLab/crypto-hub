# Frontend image, two targets:
#   dev  (docker-compose.yml):      Vite dev server with hot reload
#   prod (docker-compose.prod.yml): static build served by unprivileged nginx (config: nginx.conf)
FROM node:22-alpine AS dev
WORKDIR /app
COPY package*.json ./
RUN npm ci
COPY . .
EXPOSE 5173
CMD ["npm", "run", "dev"]

FROM dev AS build
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.27-alpine AS prod
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
