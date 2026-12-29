# D5: Energy Load Balancing

Welcome to the Physical AI Implementation of the **D5: Energy Load Balancing** project.

D5 is a priority encoding and load-balancing system that operates on a DC LED strip and two cooling fans from a low-voltage supply while abiding by a power budget.

## Priority Optimization Rules

- **Priority 1 (Ch 1 Essential Fan):** Preserved at 100% unless a hardware limit is tripped.
- **Priority 2 (Ch 2 Flexible Fan):** Preserved ahead of decorative lighting; excludes unstable `<25%` PWM duty cycles.
- **Priority 3 (Ch 3 LED Strip):** Dimmed or shed first to stay within budget.

## Physical Hardware Setup

When set up physically, the station uses:

- GAO's 217030 BLE Gateway
- 3 BLE power measurement nodes
- 2 guarded cooling fans (DC 12V, PWM compatible)
- 1 dimmable LED strip (DC 12V)
- 3 PWM switching channels (4-channel MOSFET driver board, using 3 channels)
- 1 local station controller
- 1 operator load switch
- DC power supply (12V, 5A, 60W adapter)
- Customized `0.85m x 0.55m` panel base
- 1 host PC (to run the program)
- 1 Ethernet router
- Any multimeter for testing

## Project Directory Structure

```text
d5-energy-load-balancing/
├── .github/
│   └── workflows/
│       └── ci.yml
├── docker-compose.yml
├── hardware_simulator.py
├── README.md
├── mosquitto/
│   └── config/
│       └── mosquitto.conf
├── backend/
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── app/
│   │   ├── main.py
│   │   ├── config.py
│   │   ├── database.py
│   │   ├── diagnostics.py
│   │   ├── models.py
│   │   ├── mqtt_resilience.py
│   │   ├── schemas.py
│   │   ├── hal/
│   │   │   ├── base.py
│   │   │   ├── gao_gateway.py
│   │   │   ├── serial_controller.py
│   │   │   └── synthetic.py
│   │   └── ai/
│   │       ├── calibration.py
│   │       ├── forecaster.py
│   │       └── optimizer.py
│   └── tests/
│       ├── conftest.py
│       └── test_state_machine_and_bounds.py
└── frontend/
    ├── Dockerfile
    ├── package.json
    ├── tsconfig.json
    ├── tailwind.config.ts
    └── src/
        └── app/
            ├── layout.tsx
            ├── globals.css
            └── page.tsx
```
Architecture & Services
The backend is built with Python (FastAPI, SQLAlchemy async, greenlet) and paired with a TypeScript/CSS frontend. Under Docker Compose, the stack runs four services:

- **d5_backend
- **d5_frontend
- **d5_mosquitto
- **d5_postgres

Running & Verifying Locally
1. Run Backend Tests (pytest) in .venv
```
cd backend
source .venv/Scripts/activate
python -m pip install pytest httpx "sqlalchemy[asyncio]" greenlet
python -m pytest -v
```
2. Validate & Run the Docker Stack
i) Open Docker Desktop.
ii) From the project root (d5-energy-load-balancing), run:
```
docker version
docker compose config -q
docker compose up --build -d
```
3. Optional Hardware Simulator, Diagnostics & CSV Export
```
python hardware_simulator.py
Frontend dashboard: http://localhost:3000
```
[![Architecture diagram of gao-projects/d5-energy-load-balancing](https://gitdiagram.com/gao-projects/d5-energy-load-balancing/diagram.png)](https://gitdiagram.com/gao-projects/d5-energy-load-balancing?utm_source=readme&utm_medium=picture)

If you have any questions regarding the development of this project, please feel free to reach out to me via Teams or E-Mail.

University E-Mail: aanwar08@uoguelph.ca

Personal E-Mail: alvinaianwar@gmail.com

## This project was implemented by Alvina Anwar.
