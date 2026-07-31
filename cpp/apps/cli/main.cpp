#include <iostream>

#include "quant/core/version.hpp"

int main() {
    std::cout << "quant-core " << quant::core::version() << '\n';
    return 0;
}
