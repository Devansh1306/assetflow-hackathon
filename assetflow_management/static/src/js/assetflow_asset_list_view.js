/** @odoo-module **/

import { ListController } from "@web/views/list/list_controller";
import { listView } from "@web/views/list/list_view";
import { registry } from "@web/core/registry";

export class AssetFlowAssetListController extends ListController {
    async onImportAssetsClick() {
        await this.actionService.doAction("assetflow_management.action_asset_import_assets");
    }
}

export const assetFlowAssetListView = {
    ...listView,
    Controller: AssetFlowAssetListController,
    buttonTemplate: "assetflow_management.AssetListView.Buttons",
};

registry.category("views").add("assetflow_asset_list_view", assetFlowAssetListView);
