FROM node:22-alpine AS auth

RUN npm install --prefix /build keycloak-js@26.2.5 esbuild@0.25.12

RUN /build/node_modules/.bin/esbuild \
    /build/node_modules/keycloak-js/lib/keycloak.js \
    --bundle --format=esm --outfile=/build/keycloak.js

FROM nginx:1.27-alpine

COPY --from=auth /build/keycloak.js /usr/share/nginx/html/keycloak.js
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY index.html styles.css app.js /usr/share/nginx/html/

EXPOSE 80
