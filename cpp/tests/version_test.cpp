#include <string_view>

#include "quant/core/version.hpp"

int main() {
    return quant::core::version() == std::string_view{"0.1.0"} ? 0 : 1;
}
