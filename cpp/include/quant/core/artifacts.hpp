#pragma once

#include "quant/core/domain.hpp"

#include <cstdint>
#include <filesystem>
#include <string>
#include <vector>

namespace quant::core {

struct ArtifactFile {
    std::string relative_path;
    std::int64_t row_count{};
};

[[nodiscard]] std::vector<ArtifactFile> write_result_parquet(
    const std::filesystem::path& directory, const BacktestResult& result
);

[[nodiscard]] std::int64_t parquet_row_count(const std::filesystem::path& path);

}  // namespace quant::core
