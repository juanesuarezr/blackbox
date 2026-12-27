# BLACKBOX

[English](README.md) (documentación completa)

**Tu agente le pagó $10,000 a un proveedor y se cayó antes de recibir la confirmación. ¿Debe pagar otra vez?**

Si paga, quizá paga doble. Si no paga, quizá el proveedor nunca cobra. Al reiniciarse, el agente no puede
saberlo por su propia memoria.

## En palabras sencillas

BLACKBOX es una libreta para agentes de IA. El agente anota "voy a pagar" antes de pagar, y "pagado" después.
Si al volver encuentra la primera nota sin la segunda, no adivina. Lo que hace depende del proveedor:

| Proveedor | Qué puede hacer | Qué hace BLACKBOX |
|---|---|---|
| **Idempotent** (idempotente) | Reconoce una petición repetida | La envía otra vez, sin peligro |
| **Queryable** (consultable) | Dice si un pago existe | Pregunta antes de volver a enviar |
| **Opaque** (opaco) | Ninguna de las dos cosas | Se detiene y le pregunta a una persona |

Es una librería de Python que guarda esa libreta en Postgres.

## Pruébalo

**En el navegador, sin instalar nada:** [ejecuciones reales grabadas y el benchmark](https://blackbox-recovery.vercel.app) (en inglés).

Para verlo en vivo:

Necesitas Git y Docker, en marcha:

    git clone https://github.com/juanesuarezr/blackbox.git
    cd blackbox
    docker compose up

1. Abre <http://127.0.0.1:8080>.
2. Elige **Queryable** y **Kill process**, y pulsa **Start**.
3. Compara los números grandes: sin BLACKBOX, 2 pagos; con BLACKBOX, 1.
4. Elige **Opaque** y pulsa **Start again**: BLACKBOX se detiene y te pregunta a ti.

El proceso se mata de verdad. Los servicios y los pagos son simulados.

![Dos líneas de tiempo de la misma compra. Sin BLACKBOX, el proceso muere durante el pago, empieza de cero y paga otra vez: 2 pagos, $20,000. Con BLACKBOX, el proceso nuevo le pregunta al proveedor, encuentra el pago y continúa: 1 pago, $10,000.](docs/screenshots/live-queryable-kill.png)

## Instálalo en tu proyecto

    pip install blackbox-recovery

Se importa como `blackbox`. Necesita Python 3.12 y un Postgres: [cómo añadirlo a un agente](README.md#add-it-to-an-agent) (en inglés).

## Lo que no promete

- **No garantiza "exactamente una vez".** Eso depende también del proveedor.
- **También puede pagar doble** si el proveedor no reconoce peticiones repetidas: por ejemplo, cuando la red
  entrega el pago dos veces.
- **No siempre termina solo.** Con un proveedor opaco, detenerse es el resultado correcto.
- **No está listo para producción.** No tiene autenticación ni soporte `async`.
- **La idea no es nueva.** El README en inglés la compara con otras herramientas.

## Sigue leyendo (en inglés)

- [Cómo añadirlo a un agente](README.md#add-it-to-an-agent)
- [Cómo usarlo con LangGraph](docs/langgraph.md)
- [Resultados medidos](README.md#benchmark) y [dónde pierde](README.md#where-blackbox-loses)
- [Garantías y sus condiciones](docs/guarantees.md)
- [Arquitectura](docs/architecture.md)

Licencia: [Apache-2.0](LICENSE)
