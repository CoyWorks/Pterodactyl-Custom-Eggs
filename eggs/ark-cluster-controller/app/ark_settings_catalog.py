# SPDX-License-Identifier: GPL-3.0-only
"""ARK: Survival Evolved settings: file, section, name and default.

Names and defaults: https://ark.wiki.gg/wiki/Server_configuration_(Survival_Evolved), December 2026.
Settings that only exist in ARK: Survival Ascended are left out. The type follows from the default:
True/False, a whole number, a number with a decimal point, or text ("-" when there is no default).
"""
USER = "GameUserSettings.ini"
GAME = "Game.ini"
SERVER = "ServerSettings"
MODE = "/script/shootergame.shootergamemode"

TABLE = {
    (USER, SERVER): """
Rates: XPMultiplier=1.0 HarvestAmountMultiplier=1.0 HarvestHealthMultiplier=1.0 ItemStackSizeMultiplier=1.0 ResourcesRespawnPeriodMultiplier=1.0 UseOptimizedHarvestingHealth=False ClampResourceHarvestDamage=False
Taming and breeding: TamingSpeedMultiplier=1.0 AllowAnyoneBabyImprintCuddle=False DisableImprintDinoBuff=False AllowRaidDinoFeeding=False RaidDinoCharacterFoodDrainMultiplier=1.0 PreventMateBoost=False
Dinos: DinoCountMultiplier=1.0 DinoDamageMultiplier=1.0 DinoResistanceMultiplier=1.0 TamedDinoDamageMultiplier=1.0 TamedDinoResistanceMultiplier=1.0 DinoCharacterFoodDrainMultiplier=1.0 DinoCharacterHealthRecoveryMultiplier=1.0 DinoCharacterStaminaDrainMultiplier=1.0 MaxTamedDinos=5000.0 MaxPersonalTamedDinos=0 PersonalTamedDinosSaddleStructureCost=0 AutoDestroyDecayedDinos=False DisableDinoDecayPvE=False PvEDinoDecayPeriodMultiplier=1.0 PvPDinoDecay=False ServerAutoForceRespawnWildDinosInterval=0.0 AllowFlyerCarryPvE=False bForceCanRideFliers=- AllowFlyingStaminaRecovery=False AllowMultipleAttachedC4=False EnableCryoSicknessPVE=False EnableCryopodNerf=False CryopodNerfDamageMult=0.0099999998 CryopodNerfDuration=0.0 CryopodNerfIncomingDamageMultPercent=0.0 ForceGachaUnhappyInCaves=True UseFjordurTraversalBuff=False FreezeReaperPregnancy=False
Players: PlayerDamageMultiplier=1.0 PlayerResistanceMultiplier=1.0 PlayerCharacterFoodDrainMultiplier=1.0 PlayerCharacterWaterDrainMultiplier=1.0 PlayerCharacterStaminaDrainMultiplier=1.0 PlayerCharacterHealthRecoveryMultiplier=1.0 OxygenSwimSpeedStatMultiplier=1.0 AllowThirdPersonPlayer=True ServerCrosshair=True ServerForceNoHUD=False ServerHardcore=False ShowMapPlayerLocation=True ShowFloatingDamageText=False AllowHitMarkers=True AllowHideDamageSourceFromLogs=True PreventDiseases=False NonPermanentDiseases=False PreventSpawnAnimations=False globalVoiceChat=False ProximityChat=False AlwaysNotifyPlayerLeft=False DontAlwaysNotifyPlayerJoined=False AllowTekSuitPowersInGenesis=False MaxHexagonsPerCharacter=2000000000
Structures: StructureDamageMultiplier=1.0 StructureResistanceMultiplier=1.0 StructurePreventResourceRadiusMultiplier=1.0 StructurePickupTimeAfterPlacement=30.0 StructurePickupHoldDuration=0.5 AlwaysAllowStructurePickup=False AllowIntegratedSPlusStructures=True TheMaxStructuresInRange=10500 PerPlatformMaxStructuresMultiplier=1.0 MaxPlatformSaddleStructureLimit=75 PlatformSaddleBuildAreaBoundsMultiplier=1.0 OverrideStructurePlatformPrevention=False MaxGateFrameOnSaddles=0 DisableStructureDecayPvE=False PvEStructureDecayPeriodMultiplier=1.0 PvPStructureDecay=False AutoDestroyOldStructuresMultiplier=0.0 FastDecayUnsnappedCoreStructures=False OnlyAutoDestroyCoreStructures=False OnlyDecayUnsnappedCoreStructures=False DestroyUnconnectedWaterPipes=False ForceAllStructureLocking=False AllowCaveBuildingPvE=False AllowCaveBuildingPvP=True AllowCrateSpawnsOnTopOfStructures=False PvEAllowStructuresAtSupplyDrops=False EnableExtraStructurePreventionVolumes=False IgnoreLimitMaxStructuresInRangeTypeFlag=False
PvE, PvP and tribes: serverPVE=False PreventOfflinePvP=False PreventOfflinePvPInterval=0.0 PreventTribeAlliances=False TribeNameChangeCooldown=15.0 TribeLogDestroyedEnemyStructures=False TribeMergeAllowed=True TribeMergeCooldown=0.0 DisablePvEGamma=False EnablePvPGamma=False PreventOutOfTribePinCodeUse=False ExtinctionEventTimeInterval=-
World and difficulty: DifficultyOffset=1.0 OverrideOfficialDifficulty=0.0 DayCycleSpeedScale=1.0 DayTimeSpeedScale=1.0 NightTimeSpeedScale=1.0 DisableWeatherFog=False RandomSupplyCratePoints=False ClampItemStats=False ClampItemSpoilingTimes=False
Transfers: noTributeDownloads=False PreventDownloadSurvivors=False PreventDownloadItems=False PreventDownloadDinos=False PreventUploadSurvivors=False PreventUploadItems=False PreventUploadDinos=False CrossARKAllowForeignDinoDownloads=False MinimumDinoReuploadInterval=0.0 TributeCharacterExpirationSeconds=0 TributeDinoExpirationSeconds=86400 TributeItemExpirationSeconds=86400 MaxTributeCharacters=10 MaxTributeDinos=20 MaxTributeItems=50
Server: ActiveMods=- ActiveMapMod=- ActiveTotalConversion=- AutoSavePeriodMinutes=15.0 KickIdlePlayersPeriod=3600.0 AdminLogging=False AllowSharedConnections=False RCONEnabled=False RCONPort=27020 RCONServerGameLogBuffer=600.0 ServerPassword=- ServerAdminPassword=- SpectatorPassword=- BanListURL=- CustomDynamicConfigUrl=- CustomLiveTuningUrl=- AdminListURL=- AllowedCheatersURL=- BadWordListURL=- BadWordWhiteListURL=- bFilterCharacterNames=False bFilterChat=False bFilterTribeNames=False NPCNetworkStasisRangeScalePlayerCountStart=0 NPCNetworkStasisRangeScalePlayerCountEnd=0 NPCNetworkStasisRangeScalePercentEnd=0.55000001 ListenServerTetherDistanceMultiplier=1.0 LogChatMessages=False EnableMeshBitingProtection=True UseExclusiveList=False
""",
    (USER, "SessionSettings"): "Server: SessionName=- Port=7777 QueryPort=27015 MultiHome=-",
    (USER, "/Script/Engine.GameSession"): "Server: MaxPlayers=70",
    (USER, "MessageOfTheDay"): "Server: Message=- Duration=20",
    (USER, "Ragnarok"): "World and difficulty: AllowMultipleTamedUnicorns=False UnicornSpawnInterval=24 EnableVolcano=True VolcanoIntensity=1.0 VolcanoInterval=0",
    (GAME, MODE): """
Rates: GenericXPMultiplier=1.0 KillXPMultiplier=1.0 HarvestXPMultiplier=1.0 CraftXPMultiplier=1.0 SpecialXPMultiplier=1.0 CropGrowthSpeedMultiplier=1.0 CropDecaySpeedMultiplier=1.0 PoopIntervalMultiplier=1.0 HairGrowthSpeedMultiplier=1.0 LayEggIntervalMultiplier=1.0 PlayerHarvestingDamageMultiplier=1.0 DinoHarvestingDamageMultiplier=3.2 GlobalSpoilingTimeMultiplier=1.0 GlobalItemDecompositionTimeMultiplier=1.0 GlobalCorpseDecompositionTimeMultiplier=1.0 UseCorpseLifeSpanMultiplier=1.0 FuelConsumptionIntervalMultiplier=1.0 GlobalPoweredBatteryDurabilityDecreasePerSecond=3.0 ResourceNoReplenishRadiusPlayers=1.0 ResourceNoReplenishRadiusStructures=1.0 CraftingSkillBonusMultiplier=1.0 CustomRecipeEffectivenessMultiplier=1.0 CustomRecipeSkillMultiplier=1.0 BaseHexagonRewardMultiplier=1.0 HexagonCostMultiplier=1.0
Taming and breeding: MatingIntervalMultiplier=1.0 MatingSpeedMultiplier=1.0 EggHatchSpeedMultiplier=1.0 BabyMatureSpeedMultiplier=1.0 BabyFoodConsumptionSpeedMultiplier=1.0 BabyCuddleIntervalMultiplier=1.0 BabyCuddleGracePeriodMultiplier=1.0 BabyCuddleLoseImprintQualitySpeedMultiplier=1.0 BabyImprintingStatScaleMultiplier=1.0 BabyImprintAmountMultiplier=1.0 PassiveTameIntervalMultiplier=1.0 TamedDinoTorporDrainMultiplier=1.0 WildDinoTorporDrainMultiplier=1.0 TamedDinoCharacterFoodDrainMultiplier=1.0 WildDinoCharacterFoodDrainMultiplier=1.0 bDisableDinoBreeding=False bDisableDinoTaming=False bAllowUnclaimDinos=True AdjustableMutagenSpawnDelayMultiplier=1.0
Dinos: DinoTurretDamageMultiplier=1.0 bAllowFlyerSpeedLeveling=False bDisableDinoRiding=False bPassiveDefensesDamageRiderlessDinos=False bFlyerPlatformAllowUnalignedDinoBasing=False bUseTameLimitForStructuresOnly=False DestroyTamesOverLevelClamp=0 bUseDinoLevelUpAnimations=True
Players: bAllowUnlimitedRespecs=False bAllowCustomRecipes=True bAutoUnlockAllEngrams=False bOnlyAllowSpecifiedEngrams=False bUseCorpseLocator=True bShowCreativeMode=False bUseSingleplayerSettings=False MaxFallSpeedMultiplier=1.0 OverrideMaxExperiencePointsPlayer=- OverrideMaxExperiencePointsDino=-
Structures: bDisableStructurePlacementCollision=False bAllowPlatformSaddleMultiFloors=False bIgnoreStructuresPreventionVolumes=False bGenesisUseStructuresPreventionVolumes=False StructureDamageRepairCooldown=180 PvPZoneStructureDamageMultiplier=6.0 FastDecayInterval=43200 bLimitTurretsInRange=True bHardLimitTurretsInRange=False LimitTurretsNum=100 LimitTurretsRange=10000.0
PvE, PvP and tribes: bDisableFriendlyFire=False bPvEDisableFriendlyFire=False bPvEAllowTribeWar=True bPvEAllowTribeWarCancel=False bAutoPvETimer=False bAutoPvEUseSystemTime=False AutoPvEStartTimeSeconds=0.0 AutoPvEStopTimeSeconds=0.0 bIncreasePvPRespawnInterval=True IncreasePvPRespawnIntervalCheckPeriod=300.0 IncreasePvPRespawnIntervalMultiplier=2.0 IncreasePvPRespawnIntervalBaseAmount=60.0 PreventOfflinePvPConnectionInvincibleInterval=5.0 MaxNumberOfPlayersInTribe=0 MaxTribeLogs=400 MaxAlliancesPerTribe=- MaxTribesPerAlliance=- TribeSlotReuseCooldown=0.0
World and difficulty: SupplyCrateLootQualityMultiplier=1.0 FishingLootQualityMultiplier=1.0 bDisableLootCrates=False BaseTemperatureMultiplier=1.0 LimitNonPlayerDroppedItemsRange=0 LimitNonPlayerDroppedItemsCount=0 bDisableGenesisMissions=False bDisableDefaultMapItemSets=False bDisableHexagonStore=False bHexStoreAllowOnlyEngramTradeOption=False bDisableWorldBuffs=False bEnableWorldBuffScaling=False WorldBuffScalingEfficacy=1.0
""",
}

# Lists in Game.ini that normally occur on several lines.
REPEATED = {name.lower() for name in """ConfigAddNPCSpawnEntriesContainer ConfigOverrideNPCSpawnEntriesContainer
ConfigSubtractNPCSpawnEntriesContainer ConfigOverrideItemCraftingCosts ConfigOverrideItemMaxQuantity ConfigOverrideSupplyCrateItems
DinoClassDamageMultipliers DinoClassResistanceMultipliers TamedDinoClassDamageMultipliers TamedDinoClassResistanceMultipliers
DinoSpawnWeightMultipliers EngramEntryAutoUnlocks ExcludeItemIndices HarvestResourceItemAmountClassMultipliers LevelExperienceRampOverrides
NPCReplacements OverrideEngramEntries OverrideNamedEngramEntries OverridePlayerLevelEngramPoints PreventBreedingForClassNames
PreventDinoTameClassNames PreventTransferForClassNames CheatTeleportLocations""".split()}

STATS = ("Health", "Stamina", "Torpidity", "Oxygen", "Food", "Water", "Temperature", "Weight", "Melee damage", "Movement speed", "Fortitude", "Crafting skill")
STAT_BASES = {"perlevelstatsmultiplier_player": "Players per level", "perlevelstatsmultiplier_dinotamed": "Tamed dinos per level",
              "perlevelstatsmultiplier_dinotamed_add": "Tamed dinos bonus", "perlevelstatsmultiplier_dinotamed_affinity": "Tamed dinos affinity bonus",
              "perlevelstatsmultiplier_dinowild": "Wild dinos per level", "playerbasestatmultipliers": "Players at the start",
              "mutagenlevelboost": "Mutagen", "mutagenlevelboost_bred": "Mutagen, bred dinos"}


def load():
    """{(file, section in lowercase, name in lowercase): entry}"""
    result = {}
    for (file, section), text in TABLE.items():
        for line in text.strip().splitlines():
            category, _, items = line.partition(": ")
            for item in items.split():
                name, _, default = item.partition("=")
                kind = ("bool" if default in ("True", "False") else "text" if default == "-" else "float" if "." in default else "int")
                result[file, section.lower(), name.lower()] = {
                    "file": file, "section": section, "name": name, "category": category, "kind": kind,
                    "default": None if default == "-" else default}
    return result


CATALOG = load()
