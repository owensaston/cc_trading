#include "test_framework.hpp"

#include <exception>
#include <iostream>

int main() {
    std::size_t passed = 0;
    for (const auto& test : quant::test::registry()) {
        try {
            test.body();
            ++passed;
        } catch (const std::exception& error) {
            std::cerr << "FAILED: " << test.name << '\n' << error.what() << '\n';
        } catch (...) {
            std::cerr << "FAILED: " << test.name << "\nunknown exception\n";
        }
    }
    std::cout << passed << '/' << quant::test::registry().size() << " test cases passed\n";
    return passed == quant::test::registry().size() ? 0 : 1;
}
