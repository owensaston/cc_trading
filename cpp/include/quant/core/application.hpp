#pragma once

#include <filesystem>
#include <string>

namespace quant::core { class IProgressObserver; class IStrategy; }

namespace quant::core {

[[nodiscard]] std::string run_backtest_json(
    const std::string& request_json, const std::filesystem::path& data_root,
    const std::filesystem::path& artifact_root
);

[[nodiscard]] std::string run_backtest_json(
    const std::string& request_json, const std::filesystem::path& data_root,
    const std::filesystem::path& artifact_root, IStrategy* strategy
);

[[nodiscard]] std::string run_backtest_json(
    const std::string& request_json, const std::filesystem::path& data_root,
    const std::filesystem::path& artifact_root, IStrategy* strategy,
    IProgressObserver* progress_observer
);

[[nodiscard]] std::string verify_experiment_json(
    const std::filesystem::path& artifact_root, const std::string& experiment_id
);

}  // namespace quant::core
