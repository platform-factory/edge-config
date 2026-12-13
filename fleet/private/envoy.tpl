{{- if ne .Release.Namespace "edge" }}{{ fail "private pilot requires edge" }}{{ end }}
{{- $selector := dict "app.kubernetes.io/name" "private-envoy" }}
apiVersion: v1
kind: ResourceQuota
metadata: {name: no-public-services, namespace: edge}
spec:
  hard:
    services.loadbalancers: "0"
    services.nodeports: "0"
---
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata: {name: private-envoy-boundary, namespace: edge}
spec:
  podSelector: {}
  policyTypes: [Ingress, Egress]
  ingress:
    - from:
        - podSelector:
            matchLabels: {platform.thecloudgeek.io/edge-client: development}
      ports: [{protocol: TCP, port: 8443}]
  egress:
    - to:
        - namespaceSelector:
            matchLabels: {kubernetes.io/metadata.name: orders}
          podSelector:
            matchLabels: {app.kubernetes.io/name: hello-world}
      ports: [{protocol: TCP, port: 8080}]
    - to:
        - namespaceSelector:
            matchLabels: {kubernetes.io/metadata.name: kube-system}
          podSelector:
            matchExpressions:
              - {key: k8s-app, operator: In, values: [kube-dns, node-local-dns]}
        - ipBlock: {cidr: 169.254.20.10/32}
      ports: [{protocol: UDP, port: 53}, {protocol: TCP, port: 53}]
---
apiVersion: v1
kind: ConfigMap
metadata: {name: private-envoy, namespace: edge}
immutable: true
data:
  envoy.yaml: |
    static_resources:
      listeners:
        - name: private-https
          address:
            socket_address: {address: 0.0.0.0, port_value: 8443}
          filter_chains:
            - transport_socket:
                name: envoy.transport_sockets.tls
                typed_config:
                  "@type": type.googleapis.com/envoy.extensions.transport_sockets.tls.v3.DownstreamTlsContext
                  common_tls_context:
                    tls_params: {tls_minimum_protocol_version: TLSv1_2}
                    tls_certificates:
                      - certificate_chain: {filename: /tls/tls.crt}
                        private_key: {filename: /tls/tls.key}
              filters:
                - name: envoy.filters.network.http_connection_manager
                  typed_config:
                    "@type": type.googleapis.com/envoy.extensions.filters.network.http_connection_manager.v3.HttpConnectionManager
                    stat_prefix: private
                    strip_any_host_port: true
                    route_config:
                      name: orders
                      virtual_hosts:
                        - name: hello
                          domains: ["hello-world.internal.dev.example.invalid"]
                          routes:
                            - match:
                                path: "/"
                                headers:
                                  - name: ":method"
                                    string_match: {exact: GET}
                              route: {cluster: hello, timeout: 5s}
                    http_filters:
                      - name: envoy.filters.http.jwt_authn
                        typed_config:
                          "@type": type.googleapis.com/envoy.extensions.filters.http.jwt_authn.v3.JwtAuthentication
                          providers:
                            development:
                              issuer: https://issuer.dev.example.invalid
                              audiences: [orders-hello-world]
                              from_headers:
                                - {name: Authorization, value_prefix: "Bearer "}
                              forward: false
                              require_expiration: true
                              clock_skew_seconds: 5
                              local_jwks:
                                inline_string: {{ required "public verification key required" .Values.jwks | toJson | quote }}
                          rules:
                            - match: {prefix: "/"}
                              requires: {provider_name: development}
                      - name: envoy.filters.http.router
                        typed_config:
                          "@type": type.googleapis.com/envoy.extensions.filters.http.router.v3.Router
      clusters:
        - name: hello
          type: STRICT_DNS
          connect_timeout: 3s
          dns_lookup_family: V4_ONLY
          load_assignment:
            cluster_name: hello
            endpoints:
              - lb_endpoints:
                  - endpoint:
                      address:
                        socket_address: {address: hello-world.orders.svc.cluster.local, port_value: 80}
---
apiVersion: apps/v1
kind: Deployment
metadata: {name: private-envoy, namespace: edge}
spec:
  replicas: 1
  selector:
    matchLabels: {{ $selector | toJson }}
  template:
    metadata:
      labels: {{ $selector | toJson }}
    spec:
      automountServiceAccountToken: false
      enableServiceLinks: false
      securityContext:
        runAsNonRoot: true
        runAsUser: 101
        runAsGroup: 101
        fsGroup: 101
        seccompProfile: {type: RuntimeDefault}
      containers:
        - name: envoy
          image: docker.io/envoyproxy/envoy:v1.40.2@sha256:8de97e654644827d62afdbf7e1d3dc9fee01a8690d410dd1c63a30dc6b6cecbb
          command: [/usr/local/bin/envoy]
          args: [-c, /config/envoy.yaml, --concurrency, "1", --log-level, warning]
          ports: [{name: https, containerPort: 8443}]
          readinessProbe:
            tcpSocket: {port: https}
            periodSeconds: 3
          securityContext:
            allowPrivilegeEscalation: false
            readOnlyRootFilesystem: true
            capabilities: {drop: [ALL]}
          resources:
            requests: {cpu: 25m, memory: 64Mi}
            limits: {cpu: 300m, memory: 192Mi}
          volumeMounts:
            - {name: config, mountPath: /config, readOnly: true}
            - {name: tls, mountPath: /tls, readOnly: true}
      volumes:
        - name: config
          configMap: {name: private-envoy}
        - name: tls
          secret: {secretName: private-envoy-tls, defaultMode: 0440}
---
apiVersion: v1
kind: Service
metadata: {name: private-envoy, namespace: edge}
spec:
  type: ClusterIP
  selector: {{ $selector | toJson }}
  ports: [{name: https, port: 8443, targetPort: https}]
---
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata: {name: hello-world-private-envoy, namespace: orders}
spec:
  podSelector:
    matchLabels: {app.kubernetes.io/name: hello-world}
  policyTypes: [Ingress]
  ingress:
    - from:
        - namespaceSelector:
            matchLabels: {kubernetes.io/metadata.name: edge}
          podSelector:
            matchLabels: {{ $selector | toJson }}
      ports: [{protocol: TCP, port: 8080}]
