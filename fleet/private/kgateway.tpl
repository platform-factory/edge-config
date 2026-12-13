# Review only. The upstream controller requires Secret permissions outside edge.
apiVersion: gateway.kgateway.dev/v1alpha1
kind: GatewayParameters
metadata: {name: development-private, namespace: edge}
spec:
  kube:
    service:
      type: ClusterIP
    envoyContainer:
      image:
        registry: cr.kgateway.dev/kgateway-dev
        repository: envoy-wrapper
        digest: sha256:1092f92eff429a035580d79d3587ceab8cda80f6ae7aac8ad556053d635fc293
---
apiVersion: gateway.networking.k8s.io/v1
kind: Gateway
metadata: {name: kgateway-internal, namespace: edge}
spec:
  gatewayClassName: kgateway
  infrastructure:
    parametersRef:
      group: gateway.kgateway.dev
      kind: GatewayParameters
      name: development-private
  listeners:
    - name: https
      hostname: hello-world.internal.dev.example.invalid
      protocol: HTTPS
      port: 8443
      tls:
        mode: Terminate
        certificateRefs: [{kind: Secret, name: kgateway-test-tls}]
      allowedRoutes:
        kinds: [{group: gateway.networking.k8s.io, kind: HTTPRoute}]
        namespaces:
          from: Selector
          selector:
            matchLabels:
              kubernetes.io/metadata.name: orders
---
apiVersion: gateway.kgateway.dev/v1alpha1
kind: GatewayExtension
metadata: {name: orders-test-jwt, namespace: orders}
spec:
  jwt:
    validationMode: Strict
    providers:
      - name: orders
        issuer: https://issuer.dev.example.invalid
        audiences: [orders-hello-world]
        jwks:
          local:
            inline: __PUBLIC_JWKS__
---
apiVersion: gateway.kgateway.dev/v1alpha1
kind: TrafficPolicy
metadata: {name: orders-test-jwt, namespace: orders}
spec:
  jwtAuth:
    extensionRef: {name: orders-test-jwt}
