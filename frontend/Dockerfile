FROM node:18-alpine AS build
WORKDIR /app

# Copier les manifests et installer les dépendances
COPY package*.json ./
RUN npm install

# Copier le reste du code et builder
COPY . .
ARG VITE_MAPBOX_TOKEN
ENV VITE_MAPBOX_TOKEN=${VITE_MAPBOX_TOKEN}
RUN npm run build

# Vérifier que le build a créé les fichiers
RUN ls -la /app/dist || (echo "Build failed - dist directory not found" && exit 1)

# Image finale avec Nginx
FROM nginx:1.25-alpine
COPY --from=build /app/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html

# Vérifier que les fichiers sont bien copiés
RUN ls -la /usr/share/nginx/html || (echo "Files not copied correctly" && exit 1)

EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]

