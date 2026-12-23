#!/usr/bin/env bash
# Обновление уже инициализированного Minikube.
set -euo pipefail
cd "$(dirname "$0")"
k() { minikube -p minikube kubectl -- -n epl "$@"; }
for name in match-service weather-service analytics-service frontend; do
    context="services/$(echo "$name" | tr '-' '_')"
    if [[ "$name" == frontend ]]; then context=frontend; fi
    image="epl-weather-analytics-$name:latest"
    docker build -t "$image" "$context"
    minikube -p minikube image load --overwrite=true "$image"
done
k create configmap haproxy-config --from-file=k8s/haproxy.cfg --dry-run=client -o yaml | k apply -f -
k apply -f k8s/secrets.yaml
k apply -f k8s/match-pg.yaml
for name in match-service weather-service analytics frontend haproxy keycloak rabbitmq-ha; do
    k apply -f "k8s/$name.yaml"
done
if [[ -f k8s/network-policies.yaml ]]; then
    k apply -f k8s/network-policies.yaml
fi
for name in match-service weather-service analytics-service analytics-worker analytics-dispatcher frontend haproxy; do
    k rollout restart "deployment/$name"
    k rollout status "deployment/$name" --timeout=150s
done
minikube kubectl -- apply -f k8s/monitoring.yaml
minikube kubectl -- apply -f k8s/logging.yaml
k rollout status deployment/keycloak --timeout=420s

sudo install -m 0644 ops/waf.conf /etc/nginx/epl-waf.conf
sudo install -m 0644 ops/nginx.conf /etc/nginx/sites-available/epl
sudo ln -sfn /etc/nginx/sites-available/epl /etc/nginx/sites-enabled/epl
sudo nginx -t
sudo systemctl reload nginx

sudo install -m 0644 ops/systemd/epl-* /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now epl-k8s-frontend.service epl-kubernetes-backup.timer
sudo systemctl restart epl-k8s-frontend.service epl-kubernetes-backup.timer
curl -fsS --retry 12 --retry-delay 2 --retry-all-errors --cacert /etc/nginx/epl-tls/ca.crt https://10.3.7.87/api/health
