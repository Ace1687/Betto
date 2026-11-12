# C++

- Target C++17 unless told otherwise.
- Use RAII. No raw `new`/`delete` - `std::unique_ptr`, `std::vector`,
  `std::string`.
- `const` by default: const member functions, const references for parameters
  bigger than a word.
- Use `#pragma once` in headers.
- Prefer `enum class` over plain `enum`.
- Use `auto` where the type is obvious from the right-hand side, and spell it
  out where it is not.
- Initialise every variable at declaration.
- Prefer `std::array` and `std::vector` over C arrays.

## Arduino / ESP32

- `setup()` and `loop()`, with the hardware work in named functions.
- `const uint8_t PIN_X = 5;` for pins, not `#define`.
- Never `delay()` in `loop()` if anything else has to keep running - track
  `millis()` instead.
- Say which board and which libraries the sketch needs.
- Servos: `#include <ESP32Servo.h>` on ESP32, `<Servo.h>` on AVR.
