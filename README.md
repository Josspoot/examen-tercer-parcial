# Examen tercer parcial: auditoría de un dashboard financiero

**Alumno:** Josué Enmanuel Poot Mateo

## Contenido

- [Diagnóstico inicial (TODO 0)](#diagnóstico-inicial-todo-0)
- [1. Ejecución](#1-ejecución)
- [2. Diagnóstico y decisiones](#2-diagnóstico-y-decisiones)
- [3. Resultados](#3-resultados)
- [4. Decisión arquitectónica](#4-decisión-arquitectónica)
- [5. Uso responsable de IA](#5-uso-responsable-de-ia)
- [Historial de commits](#historial-de-commits)

## Diagnóstico inicial (TODO 0)

Antes de modificar el código ejecuté `pytest` y levanté el servidor para reproducir cada síntoma con peticiones GraphQL y en el navegador.

### Estado inicial de las pruebas

```text
8 failed, 4 passed, 3 skipped
```

Fallan las 2 pruebas de aislamiento, las 4 de la serie financiera y las 2 de idempotencia, las 3 omitidas son las de `tests/test_student.py`.

### Síntomas reproducidos

| # | Síntoma | Evidencia | Hipótesis inicial |
| - | ------- | --------- | ----------------- |
| 1 | El saldo y los días de la serie son incorrectos | Banco del 1 al 7 de noviembre devuelve `openingBalance: 1000.00`, `closingBalance: 11249.00` y solo 4 puntos (01, 02, 03 y 04) | `build_financial_series` no suma los movimientos anteriores al saldo inicial, no filtra `is_active` (por eso aparecen los 9,999.00 del día 3) y solo recorre los días que tienen movimientos |
| 2 | Una sesión consulta cuentas de otra empresa | Con `admin-empresa-a`, `account-b-private` devuelve `"Cuenta privada B"`, `5000.00` y `7500.00`, y `account-a-closed` también responde aunque está inactiva | `get_account_for_session` solo revisa que la cuenta exista, no compara `company_id` ni `is_active` |
| 3 | Repetir una llave crea dos movimientos | Enviar dos veces `createTransaction` con `exam-key-001` devuelve `tx-100` y luego `tx-101` | `Store.create_transaction` ignora `idempotencyKey` y siempre inserta |
| 4 | Una respuesta lenta reemplaza a una más reciente | En el navegador pedí 1–7 nov con 1.2 s y enseguida 4–7 nov sin retraso, a los 0.5 s se veía `2026-11-04 — 2026-11-07` con 2 filas y a los 2 s regresó a `2026-11-01 — 2026-11-07` con la serie vieja | `loadSeries` pinta cualquier respuesta que llegue sin comprobar si sigue siendo la petición más reciente |

### Orden de trabajo

1. **Aislamiento entre empresas**, porque es una fuga de información y la serie depende de que la cuenta sea válida.
2. **Serie financiera**, porque es la regla de negocio principal y tiene más pruebas.
3. **Idempotencia**, porque afecta los datos guardados.
4. **Respuestas fuera de orden**, porque solo afecta la vista y no tiene prueba automatizada.
5. **Pruebas propias** y README final.

## 1. Ejecución

### Requisitos previos

- Python 3.10 o superior (lo probé con Python 3.14.6).
- Git.
- No se necesitan variables de ambiente, base de datos ni Docker, los datos viven en memoria en `app/store.py`.

### Clonar e instalar

```bash
git clone https://github.com/Josspoot/examen-tercer-parcial.git
cd examen-tercer-parcial
python3 -m venv .venv
source .venv/bin/activate          # En Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt
```

### Iniciar la aplicación

```bash
uvicorn app.main:app --reload
```

- Dashboard: http://127.0.0.1:8000
- GraphiQL: http://127.0.0.1:8000/graphql (los ejemplos están en `operaciones.graphql`)

Si el puerto 8000 está ocupado se puede usar `uvicorn app.main:app --reload --port 8001` y abrir la URL con ese puerto.

### Sesiones de demostración

Son identificadores de prueba definidos en `app/store.py`, no son credenciales reales. En el dashboard se eligen en el selector de sesión, en GraphiQL se envían en el panel Headers como `{ "Authorization": "Bearer admin-empresa-a" }`.

| Sesión | Empresa | Permisos |
| ------ | ------- | -------- |
| `admin-empresa-a` | A | `accounts.read`, `transactions.read`, `transactions.write` |
| `consulta-empresa-a` | A | `accounts.read`, `transactions.read` |
| `admin-empresa-b` | B | los tres permisos |
| `sin-lectura-empresa-a` | A | ninguno |

### Pruebas

```bash
pytest
```

Resultado esperado al terminar el examen:

```text
16 passed
```

Puede aparecer un aviso de deprecación de Starlette o HTTPX, no es una falla. El servidor conserva los movimientos creados desde el dashboard hasta que se detiene, para volver a los datos iniciales basta con reiniciarlo.

## 2. Diagnóstico y decisiones

### TODO 1. Aislamiento entre empresas (`app/services.py`)

- **Síntoma y causa:** `admin-empresa-a` podía leer `account-b-private` (nombre, saldo de 5000.00 y 7500.00) y la cuenta cerrada, porque `get_account_for_session` solo validaba que la cuenta existiera.
- **Solución:** después de `require_permission(session, "accounts.read")` rechazo la cuenta con `ValidationError("Cuenta no disponible")` si no existe, si está inactiva o si su `company_id` no es el de la sesión. Es el mismo mensaje para los tres casos, así la respuesta no deja adivinar si la cuenta existe en otra empresa. Como la consulta y la mutación usan esta misma función, la regla protege a las dos.
- **Alternativa descartada:** mensajes distintos como "La cuenta pertenece a otra empresa", porque confirman que el identificador existe y eso ya es una fuga de información. También descarté filtrar en el resolver de GraphQL, porque habría que repetirlo en cada operación.
- **Evidencia:** `test_foreign_account_is_not_visible`, `test_inactive_account_is_not_available`, `test_company_owner_can_read_its_account` y mi prueba `test_company_a_cannot_write_into_company_b_account`.

### TODO 2. Serie financiera (`app/services.py`)

- **Síntoma y causa:** Banco del 1 al 7 de noviembre abría en 1000.00, cerraba en 11249.00 y tenía solo 4 días. Tenía tres defectos, ignoraba el ingreso de 200.00 del 31 de octubre, sumaba el movimiento inactivo de 9,999.00 y solo recorría los días con movimientos.
- **Solución:** recorro los movimientos una sola vez, descarto los inactivos, los anteriores a `fromDate` se suman (o restan si son egresos) al saldo inicial, los que están dentro del período se agrupan por día y los posteriores a `toDate` se ignoran. Después recorro cada fecha desde `fromDate` hasta `toDate` con `timedelta(days=1)`, un día sin movimientos queda con ingresos y egresos en `Decimal("0.00")`, `net = ingresos - egresos` y el saldo acumulado suma ese `net`. Todo se calcula con `Decimal` a partir de los datos, no hay importes escritos en el código.
- **Alternativa descartada:** rellenar los huecos después de construir la serie, porque obliga a recalcular saldos, y usar `float`, porque introduce errores de redondeo en dinero.
- **Evidencia:** las 4 pruebas visibles de la serie (Banco completo, período parcial con saldo inicial de 1400.00, Caja en -50.00 y Ahorro con siete días en cero) y mi prueba `test_single_day_period_keeps_red_balance_and_ignores_later_movements`.

### TODO 3. Idempotencia (`app/store.py`)

- **Síntoma y causa:** enviar dos veces `exam-key-001` creaba `tx-100` y `tx-101`, porque `Store.create_transaction` ignoraba la llave.
- **Solución:** dentro del mismo bloque `with self._lock` busco si ya hay un movimiento con esa llave en la misma empresa. Si existe y coinciden cuenta, fecha, tipo e importe, devuelvo el mismo movimiento sin insertar otro, si la llave existe con datos distintos lanzo `ValidationError("La llave de idempotencia ya se usó con otros datos")`, y si no existe inserto. El importe se compara como `Decimal`, por eso `"40"` y `"40.00"` son la misma operación, y la búsqueda y la inserción quedan en la misma sección crítica para que dos peticiones simultáneas no creen dos filas.
- **Llave por empresa:** elegí que la llave sea única por empresa y no en todo el almacén. Si fuera global, la Empresa B podría recibir el error "otros datos" al usar una llave que ya usó la Empresa A, y con eso sabría que esa llave existe en otra empresa. Así cada empresa tiene su propio espacio de llaves.
- **Alternativa descartada:** lanzar `ValueError`, porque GraphQL lo cambia por "No fue posible completar la operación" y el cliente no se entera de la causa, y comparar el importe como texto, porque `"25"` y `"25.00"` se tratarían como operaciones diferentes.
- **Evidencia:** `test_repeating_the_same_key_returns_the_same_transaction`, `test_reusing_a_key_with_different_data_is_rejected` y mi prueba `test_idempotency_normalizes_amount_and_is_scoped_by_company`.

### TODO 4. Respuestas fuera de orden (`dashboard/app.js`)

- **Síntoma y causa:** al pedir 1–7 nov con 1.2 s de retraso y enseguida 4–7 nov sin retraso, la gráfica mostraba el segundo período y luego regresaba al primero. `loadSeries` pintaba cualquier respuesta que llegara, sin revisar si seguía siendo la más reciente.
- **Solución:** combiné `AbortController` con un número de secuencia. Cada vez que se pulsa **Actualizar** se cancela la petición anterior con `abort()` y se incrementa la secuencia, `graphql()` recibe el `signal` para que `fetch` realmente se cancele. Antes de pintar compruebo que la secuencia de esa petición siga siendo la última, y en el `catch` ignoro el `AbortError` y cualquier respuesta obsoleta, así la cancelación no se muestra como error ni ejecuta `clearDashboard()`, que antes borraba el resultado nuevo.
- **Qué pasa con la petición anterior:** el navegador la cancela y deja de esperar su respuesta. El servidor puede terminar de procesarla, porque el retraso es un `asyncio.sleep`, pero su resultado ya no llega a la pantalla. La secuencia es una segunda protección por si la respuesta ya se había recibido justo antes del `abort()`.
- **Alternativa descartada:** desactivar el botón **Actualizar** mientras hay una petición en curso, porque obliga al usuario a esperar la consulta lenta aunque ya no le interese.
- **Evidencia:** no tiene prueba automatizada, lo comprobé en el navegador con el caso del enunciado. Antes, a los 0.5 s se veía `2026-11-04 — 2026-11-07` y a los 2 s regresaba a `2026-11-01 — 2026-11-07`, después de la corrección se queda en `2026-11-04 — 2026-11-07` con sus 4 filas.

### TODO 5. Pruebas propias (`tests/test_student.py`)

| Prueba | Tipo | Condición adicional que comprueba |
| ------ | ---- | --------------------------------- |
| `test_single_day_period_keeps_red_balance_and_ignores_later_movements` | Financiera | Un período de un solo día en Caja, con un egreso creado el 10 de noviembre, abre y cierra en -50.00 con un solo punto en cero, el movimiento posterior a `toDate` no participa |
| `test_company_a_cannot_write_into_company_b_account` | Seguridad | La mutación de Empresa A sobre `account-b-private` recibe "Cuenta no disponible", la respuesta no contiene nombre, saldo, empresa ni identificador y no se agrega ninguna fila, además `sin-lectura-empresa-a` recibe "Permiso insuficiente" |
| `test_idempotency_normalizes_amount_and_is_scoped_by_company` | Idempotencia | Un reintento con `"40"` en lugar de `"40.00"` devuelve el mismo id, otra llave con los mismos datos crea otro movimiento y la Empresa B puede usar la misma llave sin error |
| `test_concurrent_retries_with_the_same_key_create_a_single_row` | Idempotencia (extra) | 16 hilos envían la misma operación al mismo tiempo, todos reciben el mismo id y solo existe una fila, lo que confirma que la búsqueda y la inserción están dentro del mismo `lock`. Para comprobar que la prueba sí detecta el error, desactivé temporalmente la búsqueda de la llave y la prueba falló |

Las tres primeras sustituyen a los casos omitidos, la cuarta es adicional.

## 3. Resultados

- **pytest:** `16 passed` (4 que ya pasaban, 8 que fallaban al inicio y 4 propias), sin fallidas ni omitidas.
- **Banco del 1 al 7 de noviembre:** saldo inicial **1200.00** (1000.00 de saldo base más el ingreso de 200.00 del 31 de octubre) y saldo final **1450.00**.

| Fecha | Ingresos | Egresos | Net | Saldo |
| ----- | -------: | ------: | --: | ----: |
| 2026-11-01 | 300.00 | 0.00 | 300.00 | 1500.00 |
| 2026-11-02 | 0.00 | 100.00 | -100.00 | 1400.00 |
| 2026-11-03 | 0.00 | 0.00 | 0.00 | 1400.00 |
| 2026-11-04 | 50.00 | 0.00 | 50.00 | 1450.00 |
| 2026-11-05 | 0.00 | 0.00 | 0.00 | 1450.00 |
| 2026-11-06 | 0.00 | 0.00 | 0.00 | 1450.00 |
| 2026-11-07 | 0.00 | 0.00 | 0.00 | 1450.00 |

![Dashboard de Banco del 1 al 7 de noviembre con saldo inicial de 1,200.00 y final de 1,450.00](docs/dashboard-banco.png)

- **Día sin movimientos:** el 3 de noviembre solo tiene el movimiento inactivo de 9,999.00, que no participa, por eso aparece con ingresos y egresos en 0.00, `net` en 0.00 y el mismo saldo del día anterior (1400.00). El día sigue en la serie para que la gráfica y la tabla tengan todas las fechas del período.
- **Repetir una llave:** con el servidor recién iniciado, enviar dos veces `exam-key-001` devolvió `tx-100` las dos veces, y reutilizar la misma llave con importe 26.00 devolvió el error "La llave de idempotencia ya se usó con otros datos". En el dashboard, el botón **Ejecutar doble envío** muestra el mismo identificador en los dos envíos.

![Resultado del doble envío con el mismo identificador](docs/doble-envio.png)

## 4. Decisión arquitectónica

> La empresa quiere avisar al navegador cuando una cuenta entre en números rojos, aunque el cálculo se realice en segundo plano. ¿Usarías polling, SSE, WebSocket, una cola, publicación/suscripción o una combinación?

Usaría una combinación, una **cola con publicación/suscripción** para la comunicación interna y **SSE** para el transporte al navegador.

**Flujo propuesto:**

1. Al guardar un movimiento, en la misma transacción de base de datos se registra un evento `MovimientoRegistrado` en una tabla outbox, con un `event_id` único.
2. Un publicador lee la outbox y envía el evento a la cola (por ejemplo RabbitMQ o Redis Streams).
3. Un worker en segundo plano consume el evento, recalcula el saldo de la cuenta y, si pasa de positivo a negativo, publica `CuentaEnNumerosRojos` en un canal de publicación/suscripción por empresa.
4. El servidor web está suscrito a ese canal y reenvía el aviso por SSE solo a los navegadores con sesión de esa empresa y permiso `accounts.read`.
5. El dashboard escucha con `EventSource` y muestra la alerta.

**Comunicación interna contra transporte al navegador:** la cola y el pub/sub viven entre servicios del backend, garantizan la entrega a los workers, permiten reintentos y desacoplan el cálculo de la petición del usuario. SSE solo resuelve cómo llega el aviso a la pantalla. Elegí SSE y no WebSocket porque el aviso va en una sola dirección, del servidor al navegador, funciona sobre HTTP normal y se reconecta solo. El polling desperdiciaría peticiones y avisaría tarde.

**Si el consumidor está desconectado:** si el worker se cae, los mensajes se quedan en la cola sin confirmar (ack) y se procesan cuando vuelve. Si el navegador está cerrado, la alerta se guarda en una tabla de notificaciones, y al reconectarse `EventSource` envía el encabezado `Last-Event-ID` para que el servidor le mande los eventos que se perdió. Además, al abrir el dashboard se consultan las alertas pendientes.

**Evitar repetir el efecto de un evento duplicado:** las colas normalmente garantizan entrega "al menos una vez", así que el worker guarda cada `event_id` procesado con una restricción única y, si ya existe, lo ignora (la misma idea de la llave de idempotencia del TODO 3). Además, la alerta solo se genera en la transición de saldo positivo a negativo, así que un recálculo repetido no manda dos avisos, y en el navegador también ignoro un `id` de evento que ya se mostró.

## 5. Uso responsable de IA

- **En qué la usé:** usé un asistente de IA para revisar el código base, proponer la estructura de las correcciones y redactar un primer borrador de las pruebas y de este README.
- **Qué decidí y revisé yo:** el asistente me planteó dos opciones para la llave de idempotencia, global o por empresa, y elegí por empresa para no filtrar información entre empresas. También revisé que el error de llave repetida usara `ValidationError` de `app.errors` y no `ValueError`, y que en el dashboard la cancelación no pasara por `clearDashboard()`, porque eso habría vuelto a borrar el resultado nuevo.
- **Cómo comprobé las invariantes:** ejecuté `pytest` después de cada TODO (8 fallidas, luego 6, 2 y finalmente 0), sin modificar `tests/test_visible.py`. Repetí las consultas en GraphQL para confirmar los saldos de Banco, el mensaje "Cuenta no disponible" y los identificadores repetidos, y probé la carrera de peticiones en el navegador. También agregué casos que no vienen en las pruebas visibles, como un período de un día, un movimiento posterior a `toDate` y un importe escrito como `"40"`, para comprobar que la solución no dependiera solo de los datos visibles.

## Historial de commits

Cada corrección quedó en su propio commit para que se pueda revisar por separado.

| Commit | TODO | Cambio |
| ------ | ---- | ------ |
| [`4229c62`](https://github.com/Josspoot/examen-tercer-parcial/commit/4229c62) | TODO 0 | Diagnóstico inicial en el README |
| [`8555f8a`](https://github.com/Josspoot/examen-tercer-parcial/commit/8555f8a) | TODO 1 | Aislamiento por empresa y cuentas inactivas |
| [`82fbcf7`](https://github.com/Josspoot/examen-tercer-parcial/commit/82fbcf7) | TODO 2 | Saldo inicial con movimientos activos previos y todos los días del período |
| [`6b61cf5`](https://github.com/Josspoot/examen-tercer-parcial/commit/6b61cf5) | TODO 3 | Idempotencia por empresa |
| [`359d04f`](https://github.com/Josspoot/examen-tercer-parcial/commit/359d04f) | TODO 4 | Respuestas fuera de orden con AbortController y secuencia |
| [`5fe5fe1`](https://github.com/Josspoot/examen-tercer-parcial/commit/5fe5fe1) | TODO 5 | Tres pruebas propias |
| [`dd5fb1e`](https://github.com/Josspoot/examen-tercer-parcial/commit/dd5fb1e) | TODO 6 | README con ejecución, decisiones, resultados y arquitectura |
| [`4fad754`](https://github.com/Josspoot/examen-tercer-parcial/commit/4fad754) | Extra | Prueba de reintentos concurrentes |
| [`0e13991`](https://github.com/Josspoot/examen-tercer-parcial/commit/0e13991) | Extra | Capturas del dashboard |
