#pragma once

#include "quant/core/engine.hpp"

#include <filesystem>
#include <map>
#include <string>
#include <vector>

namespace quant::core {

class ManifestDataPortal final : public IDataPortal {
public:
    ManifestDataPortal(
        std::filesystem::path data_root, std::string snapshot_id,
        std::vector<std::string> universe = {}, TradingDate start_date = 0,
        TradingDate end_date = 99'991'231
    );

    [[nodiscard]] std::vector<TradingDate> trading_dates(
        TradingDate start, TradingDate end
    ) const override;
    [[nodiscard]] std::vector<MarketBar> bars(TradingDate date) const override;
    [[nodiscard]] std::optional<MarketBar> previous_bar(
        const std::string& instrument_id, TradingDate date
    ) const override;
    [[nodiscard]] std::vector<CorporateAction> corporate_actions(
        TradingDate date
    ) const override;

private:
    std::filesystem::path root_;
    std::vector<TradingDate> dates_;
    std::map<std::pair<TradingDate, std::string>, MarketBar> bars_;
    std::multimap<TradingDate, CorporateAction> actions_;
};

[[nodiscard]] std::string sha256_file(const std::filesystem::path& path);
[[nodiscard]] std::string sha256_text(const std::string& value);

}  // namespace quant::core
