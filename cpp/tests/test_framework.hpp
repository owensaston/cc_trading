#pragma once

#include <functional>
#include <sstream>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace quant::test {

struct TestCase {
    std::string name;
    std::function<void()> body;
};

inline std::vector<TestCase>& registry() {
    static std::vector<TestCase> tests;
    return tests;
}

class Registrar {
public:
    Registrar(std::string name, std::function<void()> body) {
        registry().push_back({std::move(name), std::move(body)});
    }
};

[[noreturn]] inline void fail(
    const char* expression, const char* file, int line, const std::string& message = {}
) {
    std::ostringstream output;
    output << file << ':' << line << ": assertion failed: " << expression;
    if (!message.empty()) {
        output << " (" << message << ')';
    }
    throw std::runtime_error(output.str());
}

}  // namespace quant::test

#define QUANT_JOIN_INNER(left, right) left##right
#define QUANT_JOIN(left, right) QUANT_JOIN_INNER(left, right)
#define QUANT_TEST_CASE(name, line)                                                        \
    static void QUANT_JOIN(quant_test_, line)();                                          \
    static ::quant::test::Registrar QUANT_JOIN(quant_registrar_, line)(                   \
        name, QUANT_JOIN(quant_test_, line)                                               \
    );                                                                                    \
    static void QUANT_JOIN(quant_test_, line)()
#define TEST_CASE(name) QUANT_TEST_CASE(name, __LINE__)
#define REQUIRE(expression)                                                               \
    do {                                                                                  \
        if (!(expression)) {                                                              \
            ::quant::test::fail(#expression, __FILE__, __LINE__);                        \
        }                                                                                 \
    } while (false)
#define REQUIRE_FALSE(expression) REQUIRE(!(expression))
#define REQUIRE_THROWS_AS(expression, exception_type)                                     \
    do {                                                                                  \
        bool quant_threw_expected = false;                                                \
        try {                                                                             \
            static_cast<void>(expression);                                                \
        } catch (const exception_type&) {                                                 \
            quant_threw_expected = true;                                                  \
        } catch (...) {                                                                   \
        }                                                                                 \
        if (!quant_threw_expected) {                                                      \
            ::quant::test::fail(                                                          \
                "expected exception " #exception_type " from " #expression,             \
                __FILE__, __LINE__                                                        \
            );                                                                            \
        }                                                                                 \
    } while (false)
#define FAIL(message) ::quant::test::fail("FAIL", __FILE__, __LINE__, message)
