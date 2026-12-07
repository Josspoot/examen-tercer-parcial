# Examen tercer parcial: auditoría de un dashboard financiero

**Alumno:** Josué Enmanuel Poot Mateo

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
